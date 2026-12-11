"""Local zero-egress pipeline orchestrator connecting Scanners -> Graph -> MILP -> Airlock -> T0/T1 -> OPA Gate -> M2."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from local_engine.hcl_writer import render_hcl_diff
from local_engine.ollama_manager import cached_ollama_status, check_ollama_status
from local_engine.paths import find_opa_binary, get_m2_status, get_policy_dir, get_vault_paths
from local_engine.scanners.terraform_scanner import data_class_from_tags, is_crown_jewel_tagged
from remediate.pipeline import remediate_finding

try:
    from cryptography.fernet import Fernet
    from privacy.airlock.airlock import run_airlock
    from privacy.vault.vault import TokenVault

    AIRLOCK_OK = True
except Exception:
    AIRLOCK_OK = False
    run_airlock = None
    TokenVault = None

try:
    from remediate.templates import match as t0_match

    T0_OK = True
except Exception:
    T0_OK = False
    t0_match = None

try:
    from remediate.local_model import generate as t1_generate

    T1_OK = True
except Exception:
    T1_OK = False
    t1_generate = None

try:
    from ml.mutation_engine.qa.gate_stub import gate_many

    GATE_OK = True
except Exception:
    GATE_OK = False
    gate_many = None

try:
    from risk.attack_graph import ADMIN, build_attack_graph, get_crown_jewels, resolve_entry_nodes
    from risk.pagerank import score_digraph, to_percent
    from prioritize.evaluate import attack_length, residual_prob
    from prioritize.findings import enumerate_findings, list_non_actionable
    from prioritize.interdiction import prioritize_detailed
    from prioritize.naive import naive_select

    GRAPH_OK = True
except Exception:
    GRAPH_OK = False
    ADMIN = "ADMIN_EQUIV"
    attack_length = None
    residual_prob = None
    naive_select = None


_INTERDICTION_LOCK = threading.Lock()
_SOLVER_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="argus-solver")

ProgressFn = Callable[[str, float, Dict[str, Any]], None]

CROWN_FALLBACK_WARNING = (
    "No DataClassification tags found: every bucket is treated as sensitive. "
    "Tag buckets or mark nodes on the Attack Map."
)
OPA_MISSING_WARNING = "OPA missing: verification gate skipped"
GATE_STATUSES = ("PASSED", "REJECTED", "SKIPPED_NO_OPA", "NOT_RUN")


def _emit(on_progress: Optional[ProgressFn], stage: str, progress: float, counts: Dict[str, Any]) -> None:
    if on_progress is None:
        return
    try:
        on_progress(stage, max(0.0, min(1.0, float(progress))), dict(counts))
    except Exception:
        pass  # progress reporting must never break a scan


def _scan_source(scan_result: Dict[str, Any]) -> Optional[str]:
    st = str(scan_result.get("source_type") or "")
    if st == "aws":
        return "live"
    if st in ("terraform", "tfplan", "github"):
        return "iac"
    return None


_ARN_RE = re.compile(r"^arn:aws[a-z-]*:([a-z0-9-]+):([a-z0-9-]*):(\d{12}|local|aws)?:")


def _arn_account_region(node_id: str) -> Tuple[Optional[str], Optional[str]]:
    m = _ARN_RE.match(str(node_id))
    if not m:
        return None, None
    acct = m.group(3) if m.group(3) and m.group(3).isdigit() else None
    return acct, (m.group(2) or None)


def _clean_marks(marks: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Optional[bool]]]:
    out: Dict[str, Dict[str, Optional[bool]]] = {}
    for nid, m in (marks or {}).items():
        if not isinstance(m, dict):
            continue
        cj, en = m.get("crown_jewel"), m.get("entry")
        out[str(nid)] = {
            "crown_jewel": cj if isinstance(cj, bool) else None,
            "entry": en if isinstance(en, bool) else None,
        }
    return out


def _resolve_roles(
    G: Any, resources: List[Dict[str, Any]], marks: Dict[str, Dict[str, Optional[bool]]]
) -> Dict[str, Any]:
    """Entry points and crown jewels from config, tags, exposure facts and user marks."""
    warnings: List[str] = []
    entry_reasons: Dict[str, List[str]] = {}
    crown_reasons: Dict[str, List[str]] = {}

    def add_entry(nid: str, why: str) -> None:
        if nid in G:
            entry_reasons.setdefault(nid, [])
            if why not in entry_reasons[nid]:
                entry_reasons[nid].append(why)

    def add_crown(nid: str, why: str) -> None:
        if nid in G:
            crown_reasons.setdefault(nid, [])
            if why not in crown_reasons[nid]:
                crown_reasons[nid].append(why)

    for nid in resolve_entry_nodes(G):
        add_entry(nid, "configured entry point")
    # Seed local IAM keys / users (and root roles if no IAM users/keys exist) so arbitrary
    # startup Terraform repos & AWS accounts always compute real attack paths, not just INTERNET.
    excluded_labels = {"argus-cartography-scanner"}
    has_user_or_key = False
    for nid, data in G.nodes(data=True):
        kind = data.get("kind")
        label = str(data.get("label", ""))
        if label in excluded_labels or nid in excluded_labels:
            continue
        if kind == "key":
            has_user_or_key = True
            add_entry(nid, "active IAM access key")
        elif kind == "user":
            has_user_or_key = True
            has_key_pred = any(G.nodes[p].get("kind") == "key" for p in G.predecessors(nid))
            if not has_key_pred:
                add_entry(nid, "IAM user")
    if not has_user_or_key:
        for nid, data in G.nodes(data=True):
            if data.get("kind") == "role" and G.in_degree(nid) == 0:
                add_entry(nid, "role with no inbound trust in scope")
    # Internet-facing security groups are reached through the INTERNET node (INTERNET -> range ->
    # rule -> SG), so INTERNET is the entry; seeding the SG itself would make SG fixes look useless.
    if "INTERNET" in G and G.out_degree("INTERNET") > 0:
        add_entry("INTERNET", "internet-facing security group")
    # Exposure facts from scanners: public EC2 instance -> its instance-profile role,
    # public Lambda function URL (auth NONE) -> its execution role.
    for row in resources:
        en = row.get("entry_node")
        if en:
            add_entry(str(en), str(row.get("entry_reason") or f"internet-exposed {row.get('type')}"))

    # Crown jewels: tags, frozen get_crown_jewels (ADMIN + personal_data buckets + config), marks.
    tagged_any = False
    for row in resources:
        tags = row.get("tags") or {}
        dc = row.get("data_class") if row.get("data_class") is not None else data_class_from_tags(tags)
        if is_crown_jewel_tagged(tags, dc):
            tagged_any = True
            nid = row.get("node_id")
            if nid:
                add_crown(str(nid), f"tagged DataClassification={dc}" if dc else "tagged argus:crown-jewel=true")
    for nid in get_crown_jewels(G):
        add_crown(nid, "admin-equivalent access" if nid == ADMIN else "personal-data bucket")

    marked_crown = [nid for nid, m in marks.items() if m.get("crown_jewel") is True and nid in G]
    marked_entry = [nid for nid, m in marks.items() if m.get("entry") is True and nid in G]
    for nid in marked_crown:
        add_crown(nid, "marked as crown jewel")
    for nid in marked_entry:
        add_entry(nid, "marked as entry point")

    if tagged_any:
        crown_source = "tags"
    elif marked_crown:
        crown_source = "marks"
    else:
        crown_source = "fallback_all_buckets"
        warnings.append(CROWN_FALLBACK_WARNING)
        for nid, data in G.nodes(data=True):
            if data.get("kind") == "bucket":
                add_crown(nid, "every bucket treated as sensitive (no DataClassification tags)")

    for nid, m in marks.items():
        if m.get("crown_jewel") is False:
            crown_reasons.pop(nid, None)
        if m.get("entry") is False:
            entry_reasons.pop(nid, None)
    unknown_marks = [nid for nid in marks if nid not in G]
    if unknown_marks:
        warnings.append(f"{len(unknown_marks)} saved node mark(s) refer to nodes not in this scan and were ignored.")

    return {
        "entries": list(entry_reasons),
        "crowns": list(crown_reasons),
        "entry_reasons": entry_reasons,
        "crown_reasons": crown_reasons,
        "crown_jewel_source": crown_source,
        "warnings": warnings,
    }


def _compute_graph_and_interdiction(
    session: Any,
    resources: Optional[List[Dict[str, Any]]] = None,
    marks: Optional[Dict[str, Dict[str, Optional[bool]]]] = None,
    on_progress: Optional[ProgressFn] = None,
    node_context: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    graph_payload: Dict[str, Any] = {"nodes": [], "edges": []}
    interdiction_payload: Dict[str, Any] = {
        "budget": 3,
        "baseline_likelihood": 0.0,
        "residual_likelihood": 0.0,
        "selected_findings": [],
        "edges_interdicted": [],
        "cost_spent": 0,
        "attacker_shortest_path_cost": 0.0,
        "baseline_path_cost": 0.0,
        "selected_fixes": [],
        "pareto_curve": [],
    }
    resources = list(resources or [])
    G = build_attack_graph(session)
    counts = {"nodes": G.number_of_nodes(), "edges": G.number_of_edges(), "resources": len(resources)}
    _emit(on_progress, "graph", 1.0, counts)

    roles = _resolve_roles(G, resources, marks or {})
    entries, crowns = roles["entries"], roles["crowns"]

    _emit(on_progress, "risk", 0.0, counts)
    ppr: Dict[str, float] = {}
    ppr_pct: Dict[str, float] = {}
    if entries and G.number_of_nodes() > 0:
        try:
            ppr = score_digraph(G, entry_nodes=entries)
            ppr_pct = to_percent(ppr)
        except Exception:
            ppr, ppr_pct = {}, {}
    _emit(on_progress, "risk", 1.0, counts)

    graph_payload = _graph_to_dashboard_payload(
        G,
        ppr_pct,
        entries,
        crowns,
        resources=resources,
        marks=marks or {},
        entry_reasons=roles["entry_reasons"],
        crown_reasons=roles["crown_reasons"],
        node_context=node_context or {},
    )

    _emit(on_progress, "plan", 0.0, counts)
    graph_findings = enumerate_findings(G)
    if graph_findings and entries and crowns:
        pareto = []
        budget_table: Dict[str, Any] = {}
        detail_k3 = None
        with _INTERDICTION_LOCK:
            for b in range(0, 11):
                det = prioritize_detailed(graph_findings, b, G, entry_nodes=entries, crown_jewels=crowns)
                sel_ids = list(det["selected"])
                sel_set = set(sel_ids)
                sel_edges: List[Dict[str, str]] = []
                sel_fixes: List[Dict[str, Any]] = []
                sel_items = [item for item in det["ranked"] if item["finding_id"] in sel_set]
                reduction_total = max(
                    0.0, float(det["residual_attack_prob_before"] - det["residual_attack_prob_after"])
                )
                residual_after = float(det["residual_attack_prob_after"])
                if attack_length is not None and residual_prob is not None and sel_items:
                    try:  # same evaluator for "with" and "without", so each difference is consistent
                        residual_after = float(residual_prob(attack_length(G, entries, crowns, sel_set, graph_findings)))
                    except Exception:
                        pass
                loo: Dict[str, Optional[float]] = {}
                for item in sel_items:
                    loo[item["finding_id"]] = _leave_one_out_contribution(
                        G, entries, crowns, graph_findings, sel_set, item["finding_id"], residual_after
                    )
                for idx, item in enumerate(sel_items, start=1):
                    cov = item.get("covers") or []
                    for c in cov:
                        sel_edges.append({"source": str(c[0]), "target": str(c[1])})
                    src_lbl = G.nodes[cov[0][0]].get("label", str(cov[0][0])) if cov and cov[0][0] in G else (str(cov[0][0]) if cov else "source")
                    tgt_lbl = G.nodes[cov[0][1]].get("label", str(cov[0][1])) if cov and cov[0][1] in G else (str(cov[0][1]) if cov else "target")
                    tlabel = item.get("target_label") or item.get("target", "")
                    sel_fixes.append(
                        {
                            "rank": idx,
                            "finding_id": item["finding_id"],
                            "title": f"{item.get('fix_op', 'remediate')} on {tlabel}",
                            "rule_id": (item.get("rule_ids") or ["cis.iam_no_full_admin"])[0],
                            "resource_id": str(tlabel),
                            "edge_cut": f"{src_lbl} -> {tgt_lbl}" if cov else "graph_cut",
                            # Leave-one-out: how much modeled exposure returns if only this fix is dropped
                            # from the selected plan. Depends on the other fixes; contributions need not
                            # add up to the joint improvement. None when it could not be computed.
                            "marginal_reduction": (
                                round(loo[item["finding_id"]], 4) if loo.get(item["finding_id"]) is not None else None
                            ),
                            "attribution": "leave_one_out",
                        }
                    )
                b_entry = {
                    "budget": b,
                    "joint_reduction": round(reduction_total, 4),
                    "residual_likelihood": round(float(det["residual_attack_prob_after"]), 4),
                    "selected_findings": sel_ids,
                    "edges_interdicted": sel_edges,
                    "cost_spent": sum(f["cost"] for f in sel_items),
                    "attacker_shortest_path_cost": round(float(det["objective"] or 0.0), 2),
                    "selected_fixes": sel_fixes,
                }
                budget_table[str(b)] = b_entry
                if b == 3:
                    detail_k3 = det
                naive_res_prob = float(det["residual_attack_prob_before"])
                if naive_select is not None and attack_length is not None and residual_prob is not None:
                    try:
                        n_sel = set(naive_select(G, entries, graph_findings, b, ppr=ppr if ppr_pct else None)["selected"])
                        n_len = attack_length(G, entries, crowns, n_sel, graph_findings)
                        naive_res_prob = float(residual_prob(n_len))
                    except Exception:
                        naive_res_prob = float(det["residual_attack_prob_before"])
                pareto.append(
                    {
                        "budget": b,
                        "residual": b_entry["residual_likelihood"],
                        "naive_residual": round(naive_res_prob, 4),
                        "stackelberg_residual": b_entry["residual_likelihood"],
                    }
                )
                _emit(on_progress, "plan", (b + 1) / 11.0, counts)
        if detail_k3:
            k3_entry = budget_table["3"]
            interdiction_payload = {
                "budget": 3,
                "baseline_likelihood": round(float(detail_k3["residual_attack_prob_before"]), 4),
                "residual_likelihood": k3_entry["residual_likelihood"],
                "selected_findings": k3_entry["selected_findings"],
                "edges_interdicted": k3_entry["edges_interdicted"],
                "cost_spent": k3_entry["cost_spent"],
                "attacker_shortest_path_cost": k3_entry["attacker_shortest_path_cost"],
                "baseline_path_cost": round(float(detail_k3["baseline_objective"] or 0.0), 2),
                "selected_fixes": k3_entry["selected_fixes"],
                "joint_reduction": k3_entry["joint_reduction"],
                "pareto_curve": pareto,
                "budget_table": budget_table,
                "metric": "modeled_exposure",
                "metric_note": (
                    "Modeled exposure = exp(-shortest attack-path length) over the scanned graph, using fixed "
                    "per-edge likelihoods. It ranks fixes; it is not a measured breach probability."
                ),
            }
    _emit(on_progress, "plan", 1.0, counts)
    managed = _managed_policy_exposure(G, entries, crowns)
    plan_warnings: List[str] = []
    if managed:
        interdiction_payload["non_actionable"] = managed
        for item in managed:
            plan_warnings.append(
                f"Attack path through AWS-managed policy {item['policy']} attached to "
                f"{', '.join(item['principals'])}: the fix plan cannot cut it. "
                f"Detach {item['policy']} and grant a scoped customer-managed policy instead."
            )
    meta = {
        "entries": entries,
        "crowns": crowns,
        "crown_jewel_source": roles["crown_jewel_source"],
        "warnings": list(roles["warnings"]) + plan_warnings,
        "ppr_pct": ppr_pct,
        "node_ids": set(G.nodes()),
        "counts": counts,
        "G": G,
    }
    return graph_payload, interdiction_payload, meta


def _leave_one_out_contribution(
    G: Any,
    entries: List[str],
    crowns: List[str],
    graph_findings: List[Dict[str, Any]],
    selected: set,
    finding_id: str,
    residual_after: float,
) -> Optional[float]:
    """Modeled exposure regained if `finding_id` alone is removed from the selected plan."""
    if attack_length is None or residual_prob is None:
        return None
    try:
        without = set(selected) - {finding_id}
        res_without = float(residual_prob(attack_length(G, entries, crowns, without, graph_findings)))
    except Exception:
        return None
    return max(0.0, res_without - residual_after)


def _managed_policy_exposure(G: Any, entries: List[str], crowns: List[str]) -> List[Dict[str, Any]]:
    """AWS-managed policy statements that lie on an entry -> crown-jewel path.

    prioritize.findings treats these statements as non-actionable (the real fix is to detach the
    managed policy), so the MILP can never cut paths through them. Report them so the plan is honest.
    """
    if not GRAPH_OK or not entries or not crowns:
        return []
    try:
        import networkx as nx

        reach_from_entries: set = set()
        for e in entries:
            if e in G:
                reach_from_entries |= nx.descendants(G, e) | {e}
        reach_to_crowns: set = set()
        for c in crowns:
            if c in G:
                reach_to_crowns |= nx.ancestors(G, c) | {c}
        out: List[Dict[str, Any]] = []
        for f in list_non_actionable(G):
            stmt = f["target"]
            if stmt not in reach_from_entries or stmt not in reach_to_crowns:
                continue
            policies = [p for p in G.predecessors(stmt)] or [stmt]
            principals: List[str] = []
            for pol in policies:
                for pr in G.predecessors(pol):
                    lbl = str(G.nodes[pr].get("label", pr))
                    if pr in reach_from_entries and lbl not in principals:
                        principals.append(lbl)
            out.append(
                {
                    "statement": str(stmt),
                    "policy": ", ".join(str(G.nodes[p].get("label", p)) for p in policies),
                    "principals": principals or ["an entry principal"],
                }
            )
        return out
    except Exception:
        return []


_KIND_COLUMNS = {
    "internet": 60,
    "key": 160,
    "iprange": 160,
    "user": 300,
    "iprule": 300,
    # sg and role share a column so they are spread vertically instead of drawn on top of each other
    "sg": 460,
    "role": 460,
    "policy": 620,
    "vpc": 620,
    "stmt": 740,
    "bucket": 900,
    "admin": 900,
}


def _graph_to_dashboard_payload(
    G,
    ppr_pct: Dict[str, float],
    entries: List[str],
    crowns: List[str],
    *,
    resources: Optional[List[Dict[str, Any]]] = None,
    marks: Optional[Dict[str, Dict[str, Optional[bool]]]] = None,
    entry_reasons: Optional[Dict[str, List[str]]] = None,
    crown_reasons: Optional[Dict[str, List[str]]] = None,
    node_context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    import networkx as nx

    entry_set = set(entries)
    crown_set = set(crowns)
    marks = marks or {}
    ctx = node_context or {}
    res_by_node: Dict[str, Dict[str, Any]] = {}
    for row in resources or []:
        nid = row.get("node_id")
        if nid and nid not in res_by_node:
            res_by_node[str(nid)] = row

    from_entry: set[str] = set()
    for e in entry_set:
        if e in G:
            from_entry.add(e)
            from_entry.update(nx.descendants(G, e))

    to_crown: set[str] = set()
    for c in crown_set:
        if c in G:
            to_crown.add(c)
            to_crown.update(nx.ancestors(G, c))

    by_col: Dict[int, List[str]] = {}
    for nid, data in G.nodes(data=True):
        col = _KIND_COLUMNS.get(data.get("kind", "role"), 500)
        by_col.setdefault(col, []).append(nid)

    nodes = []
    col_order = {c: idx for idx, c in enumerate(sorted(by_col))}
    for col, ids in by_col.items():
        n = len(ids)
        # Stagger alternate columns so long labels in neighbouring columns do not collide.
        stagger = 30 if col_order[col] % 2 else 0
        for i, nid in enumerate(sorted(ids)):
            data = G.nodes[nid]
            y = int(40 + stagger + ((i + 0.5) / max(1, n)) * 340)
            details = {k: v for k, v in data.items() if k not in ("kind", "label")}
            row = res_by_node.get(str(nid))
            if row is not None:
                details.update(
                    {
                        "account_id": row.get("account_id"),
                        "region": row.get("region"),
                        "tags": dict(row.get("tags") or {}),
                        "source": row.get("source"),
                        "data_class": row.get("data_class"),
                        "resource_type": row.get("type"),
                    }
                )
                if row.get("address"):
                    details["address"] = row.get("address")
            else:
                acct, rgn = _arn_account_region(str(nid))
                acct = acct or (ctx.get("account_id") if data.get("kind") not in ("internet", "admin") else None)
                if acct:
                    details["account_id"] = acct
                if rgn:
                    details["region"] = rgn
                if ctx.get("source") and data.get("kind") not in ("internet", "admin"):
                    details["source"] = ctx.get("source")
            if entry_reasons and nid in entry_reasons:
                details["entry_reasons"] = list(entry_reasons[nid])
            if crown_reasons and nid in crown_reasons:
                details["crown_jewel_reasons"] = list(crown_reasons[nid])
            if nid in marks:
                details["mark"] = dict(marks[nid])
            nodes.append(
                {
                    "id": str(nid),
                    "label": str(data.get("label", nid)),
                    "kind": str(data.get("kind", "node")),
                    "risk": round(float(ppr_pct.get(nid, 25.0)), 1),
                    "isEntry": nid in entry_set,
                    "isCrownJewel": nid in crown_set,
                    "x": col,
                    "y": y,
                    "details": details,
                }
            )

    edges = []
    for u, v, data in G.edges(data=True):
        on_attack = (u in from_entry and v in to_crown) or (
            data.get("etype") in ("DIRECT_ADMIN", "CAN_ESCALATE", "CAN_ACCESS")
        )
        edges.append(
            {
                "source": str(u),
                "target": str(v),
                "etype": str(data.get("etype", "EDGE")),
                "p": round(float(data.get("p", 0.5)), 3),
                "isAttackPath": on_attack,
                **({"access_scope": data["access_scope"]} if "access_scope" in data else {}),
            }
        )
    return {"nodes": nodes, "edges": edges}


# Resource types each scored rule is evaluated against (Terraform type names; the AWS scanner uses the
# same names). Used for the denominator of score_pct: the share of checked resources that pass.
_RULE_CHECKED_TYPES: Dict[str, Tuple[str, ...]] = {
    "dpdp.rule6_encryption": ("aws_s3_bucket", "aws_db_instance", "aws_rds_cluster", "aws_ebs_volume"),
    "dpdp.rule6_public_exposure": (
        "aws_s3_bucket", "aws_security_group", "aws_iam_policy", "aws_iam_role_policy",
        "aws_iam_user_policy", "aws_iam_group_policy", "aws_iam_role", "aws_iam_user",
    ),
    "dpdp.rule7_logging": ("aws_s3_bucket", "aws_cloudtrail"),
    "dpdp.rule8_retention": ("aws_s3_bucket",),
}
# Account-level controls (root MFA, CloudTrail, GuardDuty) add one checked "resource" per live account.
_RULE_ACCOUNT_LEVEL = ("dpdp.rule6_public_exposure", "dpdp.rule7_logging")


def _checked_counts(resources: Optional[List[Dict[str, Any]]]) -> Dict[str, Optional[int]]:
    if not resources:
        return {rid: None for rid in _RULE_CHECKED_TYPES}
    accounts = {r.get("account_id") for r in resources if r.get("source") == "live" and r.get("account_id")}
    out: Dict[str, Optional[int]] = {}
    for rid, types in _RULE_CHECKED_TYPES.items():
        n = sum(1 for r in resources if r.get("type") in types)
        if rid in _RULE_ACCOUNT_LEVEL:
            n += len(accounts)
        out[rid] = n
    return out


def _build_compliance_summary(
    findings: List[Dict[str, Any]], region: str, resources: Optional[List[Dict[str, Any]]] = None
) -> List[Dict[str, Any]]:
    buckets = {
        "dpdp.rule6_encryption": [],
        "dpdp.rule6_public_exposure": [],
        "dpdp.rule7_logging": [],
        "dpdp.rule8_retention": [],
        "dpdp.rule15_residency": [],
    }
    for f in findings:
        rid = f.get("rule_id", "")
        if "rule6a" in rid or "encryption" in rid:
            buckets["dpdp.rule6_encryption"].append(f)
        elif "public" in rid or "sg_open" in rid or "iam" in rid or "mfa" in rid:
            buckets["dpdp.rule6_public_exposure"].append(f)
        elif "logging" in rid or "rule7" in rid or "versioning" in rid:
            buckets["dpdp.rule7_logging"].append(f)
        elif "lifecycle" in rid or "rule8" in rid or "retention" in rid:
            buckets["dpdp.rule8_retention"].append(f)
        elif "rule15" in rid:
            buckets["dpdp.rule15_residency"].append(f)

    defs = [
        ("dpdp.rule6_encryption", "Rule 6 Encryption (KMS / RDS)", "Data Security & Storage", "Section 8 safeguards: KMS/AES-256 at rest and RDS storage encryption."),
        ("dpdp.rule6_public_exposure", "Rule 6 Public Access & IAM", "Access Control", "Zero unauthorized citizen PII exposure on S3, SG, and IAM."),
        ("dpdp.rule7_logging", "Rule 6a/7 Audit Logging & Recovery", "Auditing & Traceability", "CloudTrail, S3 access logging, and versioning enabled."),
        ("dpdp.rule8_retention", "Rule 8 Retention & Erasure", "Lifecycle Governance", "Lifecycle expiration policies enforce data minimization."),
    ]
    checked = _checked_counts(resources)
    out: List[Dict[str, Any]] = []
    for rid, name, cat, desc in defs:
        items = buckets[rid]
        # A finding that is still reported by the scan is open, whether or not someone approved it or
        # exported a patch: only a re-scan that no longer finds it (with coverage) closes it. The
        # backend folds re-scan-confirmed fixes into score_pct (StateManager.recalculate).
        active = list(items)
        failing_resources = {
            str(f.get("resource_address") or f.get("resource_name") or f.get("resource_id") or f.get("finding_id"))
            for f in active
        }
        n_checked = checked.get(rid)
        if n_checked:
            n_checked = max(n_checked, len(failing_resources))
            pct = int(round(100 * (n_checked - len(failing_resources)) / n_checked))
        else:
            pct = 100 if not active else 0
        status = "PASS" if len(active) == 0 else ("WARNING" if len(active) == 1 else "FAIL")
        out.append(
            {
                "rule_id": rid,
                "name": name,
                "score_pct": pct,
                "failing_count": len(active),
                "violations_count": len(active),
                "review_count": 0,
                "status": status,
                "is_visibility_flag": False,
                "category": cat,
                "description": desc,
                "finding_ids": [f["finding_id"] for f in items],
                "checked_count": n_checked,
            }
        )

    r15 = buckets["dpdp.rule15_residency"]
    out.append(
        {
            "rule_id": "dpdp.rule15_residency",
            "name": f"Rule 15 Data Residency ({region})",
            "score_pct": None,
            "failing_count": 0,
            "violations_count": 0,
            "review_count": len(r15),
            "status": "FLAGGED" if r15 else "PASS",
            "is_visibility_flag": True,
            "category": "Geographic Sovereignty",
            "description": "Visibility Flag: Personal-data resources verified against approved Indian residency regions.",
            "finding_ids": [f["finding_id"] for f in r15],
            "residency": {
                "home_region": region,
                "cross_border_resources": [f.get("resource_name", f.get("resource_id")) for f in r15],
            },
        }
    )
    return out


def _match_resource(raw: Dict[str, Any], by_address: Dict[str, Dict[str, Any]], by_id: Dict[str, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    addr = raw.get("resource_address")
    if addr and addr in by_address:
        return by_address[addr]
    rid = raw.get("resource_id")
    if rid is None:
        return None
    acct = raw.get("account_id")
    row = by_id.get(f"{acct}|{rid}") if acct else None
    return row or by_id.get(f"|{rid}") or by_id.get(str(rid))


def _build_inventory(
    resources: List[Dict[str, Any]],
    raw_findings: List[Dict[str, Any]],
    graph_meta: Dict[str, Any],
) -> List[Dict[str, Any]]:
    by_address: Dict[str, Dict[str, Any]] = {}
    by_id: Dict[str, Dict[str, Any]] = {}
    for row in resources:
        if row.get("address"):
            by_address.setdefault(str(row["address"]), row)
        for key in (row.get("resource_id"), row.get("node_id")):
            if key:
                by_id.setdefault(f"{row.get('account_id') or ''}|{key}", row)
                by_id.setdefault(str(key), row)
    counts: Dict[int, int] = {}
    for raw in raw_findings:
        row = _match_resource(raw, by_address, by_id)
        if row is not None:
            counts[id(row)] = counts.get(id(row), 0) + 1

    node_ids = graph_meta.get("node_ids") or set()
    entries = set(graph_meta.get("entries") or [])
    crowns = set(graph_meta.get("crowns") or [])
    ppr = graph_meta.get("ppr_pct") or {}
    kinds = graph_meta.get("kinds") or {}
    out: List[Dict[str, Any]] = []
    for row in resources:
        nid = row.get("node_id")
        nid = nid if nid in node_ids else None
        inv = dict(row)
        inv.update(
            {
                "kind": kinds.get(nid) if nid else None,
                "node_id": nid,
                "is_entry": bool(nid and nid in entries) or bool(row.get("entry_node") and row.get("entry_node") in entries),
                "is_crown_jewel": bool(nid and nid in crowns),
                "findings_count": counts.get(id(row), 0),
                "risk": round(float(ppr[nid]), 1) if (nid and nid in ppr) else None,
            }
        )
        out.append(inv)
    return out


def _airlock_failure_reason(exc: BaseException) -> str:
    msg = str(exc).strip().splitlines()[0] if str(exc).strip() else ""
    return f"{type(exc).__name__}: {msg}"[:300] if msg else type(exc).__name__


ROUTE_STATUS = {"auto_applied": ("APPLIED", "APPLIED"), "queued": ("NEEDS_APPROVAL", "NEEDS_REVIEW"),
                "escalated": ("ESCALATED", "ESCALATED")}

# Plain-language action for each policy rule, shown as the finding title. Unknown rules keep the raw id.
RULE_ACTIONS = {
    "cis.s3_default_encryption": "Turn on default encryption for {name}",
    "cis.s3_public_access_block": "Block public access to {name}",
    "cis.sg_open_ingress": "Close internet-wide (0.0.0.0/0) ingress on {name}",
    "cis.iam_no_full_admin": "Remove full-admin (*:*) permissions from {name}",
    "dpdp.rule6_encryption": "Encrypt personal data in {name} (DPDP Rule 6)",
    "dpdp.rule6_public_exposure": "Remove public exposure of {name} (DPDP Rule 6)",
    "dpdp.rule6_logging": "Turn on access logging for {name} (DPDP Rule 6)",
    "dpdp.rule6_versioning": "Turn on object versioning for {name} (DPDP Rule 6)",
    "dpdp.rule6_sg_open_ingress": "Restrict open ingress on {name} (DPDP Rule 6)",
    "dpdp.rule6_account_mfa": "Require MFA for account users (DPDP Rule 6)",
    "dpdp.rule6a": "Use a customer-managed KMS key for {name} (DPDP Rule 6a)",
    "dpdp.rule6a_rds": "Encrypt database {name} with a KMS key (DPDP Rule 6a)",
    "dpdp.rule7_logging": "Turn on CloudTrail audit logging for {name} (DPDP Rule 7)",
    "dpdp.rule7_detection": "Turn on GuardDuty threat detection (DPDP Rule 7)",
    "dpdp.rule8_lifecycle": "Add a retention lifecycle to {name} (DPDP Rule 8)",
    "dpdp.rule8_retention": "Set a retention period for {name} (DPDP Rule 8)",
    "dpdp.rule15_region": "Keep {name} in an approved region (DPDP Rule 15)",
    "dpdp.rule15_residency": "Keep {name} in an approved region (DPDP Rule 15)",
}


def finding_title(rule_id: str, resource_name: Any) -> str:
    name = str(resource_name) if resource_name not in (None, "") else "the resource"
    template = RULE_ACTIONS.get(rule_id)
    return template.format(name=name) if template else f"Remediate {rule_id} on {name}"


def build_remediation_hooks(
    *,
    graph_ctx: Optional[Dict[str, Any]] = None,
    ollama: Optional[Dict[str, Any]] = None,
    opa_bin: Optional[str] = None,
    policy_dir: Optional[Path] = None,
    vault_paths: Optional[Tuple[Path, Path]] = None,
    warnings: Optional[List[str]] = None,
) -> Tuple[Any, Dict[str, Any]]:
    """The Phase 7 hooks for this machine. Reads this module's globals at call time, so tests can replace any stage.

    Returns (Hooks, trust_status). `warnings`, when given, receives what the user must know (airlock, OPA, T2).
    """
    from remediate import remote_opt
    from remediate.pipeline import Hooks
    from remediate.pipeline.breaker import default_breaker
    from remediate.pipeline.t1 import sample_profile_a
    from remediate.pipeline.trust import get_engine

    warn = warnings.append if warnings is not None else (lambda _w: None)
    ollama = ollama if ollama is not None else cached_ollama_status()
    if opa_bin is None:
        opa_bin = find_opa_binary()
    policy_dir = policy_dir or get_policy_dir()
    vault_db, vault_key = vault_paths or get_vault_paths()

    vault = None
    airlock_available = AIRLOCK_OK and run_airlock is not None and TokenVault is not None
    if airlock_available:
        try:
            vault = TokenVault(db_path=vault_db, key_path=vault_key)
        except Exception as exc:
            airlock_available = False
            warn(f"Privacy vault could not be opened ({type(exc).__name__}); local model tier (T1) disabled.")
    else:
        warn("Privacy airlock unavailable: local model tier (T1) disabled; only deterministic templates run.")

    selected_m1 = (
        "argus-m1-sft"
        if ollama.get("argus_sft_ready")
        else ("argus-m1-rft" if ollama.get("argus_rft_ready") else (ollama.get("base_model") or None))
    )
    if selected_m1 and not selected_m1.startswith("argus-m1"):
        warn(f"Tier 1 uses the base model {selected_m1} (not fine-tuned): every draft still has to pass the gate.")
    t1_ready = bool(airlock_available and T1_OK and t1_generate is not None and ollama.get("running") and selected_m1)

    gate_can_run = bool(GATE_OK and gate_many is not None and opa_bin)
    if not gate_can_run:
        warn(OPA_MISSING_WARNING if not opa_bin else "Verification gate module unavailable: verification gate skipped")

    engine = get_engine()
    trust_status = engine.status()
    try:
        breaker_state = default_breaker().state
    except Exception:
        breaker_state = "OPEN"  # fail closed
    trust_status["breaker_state"] = breaker_state
    t2_on = remote_opt.enabled()
    if t2_on:
        warn("T2 remote tier is ON (ARGUS_T2_ENABLED=true): sanitized records may leave this machine.")

    def _airlock(rec: Dict[str, Any], rule: str):
        from local_engine import s3_contract

        if rule == s3_contract.RULE:
            s3_contract.check_policy(policy_dir)
        return run_airlock(rec, rule, vault=vault, policy_dir=policy_dir)

    def _rehydrate(obj: Any, refs: Dict[str, str]) -> Any:
        try:
            from privacy.vault.tokenizer import rehydrate

            return rehydrate(obj, refs, vault=vault)
        except Exception:
            return obj  # tokens stay in place; the principal check then refuses to pass the patch

    def _t1_simple(sanitized: Dict[str, Any]) -> List[Dict[str, Any]]:
        return list(t1_generate(sanitized, n=1, model=selected_m1) or [])

    def _t1_cohort(sanitized: Dict[str, Any]) -> List[Dict[str, Any]]:
        return sample_profile_a(sanitized, selected_m1, host=ollama.get("host"))

    try:
        from local_engine.paths import get_exports_dir

        auto_dir: Optional[Path] = Path(get_exports_dir()) / "auto_apply"
    except Exception:
        auto_dir = None

    hooks = Hooks(
        airlock=_airlock if (airlock_available and vault is not None) else None,
        rehydrate=_rehydrate if vault is not None else None,
        t0=t0_match if (T0_OK and t0_match is not None) else None,
        # profile-A sampling (8 drafts with logprobs) only when M2 can score them; otherwise one draft is enough
        t1_cohort=_t1_cohort if (t1_ready and engine.usable) else None,
        t1_simple=_t1_simple if t1_ready else None,
        t1_model=selected_m1,
        t2=(lambda s: remote_opt.generate(s, n=1)) if t2_on else None,
        gate_many=gate_many if gate_can_run else None,
        graph_ctx=graph_ctx,
        engine=engine,
        breaker_state=breaker_state,
        exports_dir=auto_dir,
        t1_allowed=t1_ready,
    )
    return hooks, trust_status


def finding_entry_from_outcome(
    raw: Dict[str, Any],
    out: Dict[str, Any],
    *,
    certified: bool = False,
    trust_status: Optional[Dict[str, Any]] = None,
    scan_source: Optional[str] = None,
    account_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """The dashboard finding object (dashboard/src/types iamFindings) for one Phase 7 outcome."""
    fid, rule_id = raw["finding_id"], raw["rule_id"]
    account_ids = account_ids or []
    route = out["route"]
    decision = out["decision"]
    is_escalated = route == "escalated"
    auto_apply_status, status = ROUTE_STATUS.get(route, ROUTE_STATUS["escalated"])
    p_hat = decision.get("p_hat")
    compiled = out.get("compiled") or {}
    attrs = raw.get("attributes") or {}
    entry = {
        "finding_id": fid,
        "rule_id": rule_id,
        "rule_title": rule_id,
        "title": finding_title(rule_id, raw.get("resource_name", raw.get("resource_id"))),
        "resource_id": out.get("resource_ref") or "RESOURCE_1",
        "resource_name": raw.get("resource_name", raw.get("resource_id")),
        "canonical_resource_id": raw.get("resource_id"),
        "resource_incarnation": raw.get("resource_incarnation"),
        "resource_type": raw.get("resource_type", "AWSS3Bucket"),
        "severity": "MEDIUM" if raw.get("is_warning") else ("CRITICAL" if "public" in rule_id or "admin" in rule_id or "rule6a" in rule_id else "HIGH"),
        "status": status,
        "auto_apply_status": auto_apply_status,
        "m2_confidence": p_hat,
        "confidence": round(float(p_hat), 4) if p_hat is not None else "n/a",
        "threshold": decision.get("threshold_used") or decision.get("bayes_cutoff") or 0.95,
        "conformal_threshold": decision.get("tau") if decision.get("tau") is not None else 0.95,
        "threshold_used": decision.get("threshold_used"),
        "top_contributors": decision.get("top_contributors") or [],
        "decision": decision.get("action"),
        "decision_reasons": decision.get("reasons") or [],
        "breaker_state": decision.get("breaker_state"),
        "certified": certified,
        "autonomy": (trust_status or {}).get("autonomy", "OFF"),
        "reason": out["reason"],
        "escalated": is_escalated,
        "route": route,
        "tier_used": "T3" if is_escalated else out["tier_used"],
        "generator_model": "human" if is_escalated else out["generator_model"],
        "candidates_considered": out.get("candidates_considered", 0),
        "latency_ms": out["latency_ms"],
        "cost": 2 if is_escalated else 1,
        "source_file": raw.get("source_file"),
        "hcl_before": raw.get("hcl_before"),
        "patch_ir": out["candidate"],
        "privacy_receipt_id": out["receipt"]["receipt_id"],
        "trust_record_id": out["trust_record_id"],
        "source": raw.get("source") or scan_source,
        "account_id": raw.get("account_id") or (account_ids[0] if scan_source == "live" and len(account_ids) == 1 else None),
        "region": raw.get("region") or (attrs.get("region") if isinstance(attrs, dict) else None),
        "resource_address": raw.get("resource_address"),
        "gate_status": out["gate"]["status"],
        "gate_checks": out["gate"].get("checks"),
        "gate_reasons": out["gate"].get("reasons") or [],
        "risk_delta": out.get("risk_delta"),
        "plain_diff": out.get("plain_diff") or [],
        "change_plan": {
            "compilable": compiled.get("compilable"),
            "disruptive": compiled.get("disruptive"),
            "inverse_exact": compiled.get("inverse_exact"),
            "requires_input": compiled.get("requires_input") or [],
            "boto3": compiled.get("boto3") or [],
            "rollback_boto3": compiled.get("rollback_boto3") or [],
            "notes": compiled.get("notes") or [],
            "patch_sha": compiled.get("patch_sha"),
        } if compiled else None,
        "applied": out.get("applied"),
        "remediation_status": "APPLIED" if route == "auto_applied" else None,
    }
    if raw.get("plan_file"):
        entry["plan_file"] = raw.get("plan_file")
    if rule_id == "cis.s3_public_access_block" and entry["source"] == "live" and raw.get("resource_id"):
        from local_engine import s3_contract
        entry["rule_contract"] = s3_contract.VERSION
        entry["policy_sha256"] = s3_contract.POLICY_SHA256
    entry["diff"] = render_hcl_diff(entry)
    return entry


def outcome_summary(out: Dict[str, Any]) -> Dict[str, Any]:
    """The compact per-finding record the API writes to the audit log and the approval queue."""
    decision = out["decision"]
    return {
        "finding_id": out["finding_id"], "rule_id": out["rule_id"], "route": out["route"],
        "tier_used": "T3" if out["route"] == "escalated" else out["tier_used"],
        "gate_status": out["gate"]["status"], "gate_checks": out["gate"].get("checks"),
        "action": decision.get("action"), "p_hat": decision.get("p_hat"),
        "threshold_used": decision.get("threshold_used"), "top_contributors": decision.get("top_contributors") or [],
        "decision_reasons": decision.get("reasons") or [], "breaker_state": decision.get("breaker_state"),
        "reason": out["reason"], "receipt_id": out["receipt"]["receipt_id"],
        "trust_record_id": out["trust_record_id"], "trust_record": out["trust_record"],
        "patch_sha": (out.get("compiled") or {}).get("patch_sha"), "applied": out.get("applied"),
        "risk_delta": out.get("risk_delta"), "plain_diff": out.get("plain_diff") or [],
        "latency_ms": out["latency_ms"],
    }


def remediate_single_finding(
    raw: Dict[str, Any],
    *,
    graph_ctx: Optional[Dict[str, Any]] = None,
    entry_ctx: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Run one finding through the Phase 7 pipeline again (POST /api/findings/{id}/remediate).

    Returns {"finding": dashboard entry, "outcome": summary, "receipt": ..., "warnings": [...]}.
    """
    from remediate.pipeline import remediate_finding

    warnings: List[str] = []
    hooks, trust_status = build_remediation_hooks(graph_ctx=graph_ctx, warnings=warnings)
    if graph_ctx is None:
        warnings.append("No attack graph for this finding in this session: graph risk check (b) not run.")
    ctx = dict(entry_ctx or {})
    ctx["trust_status"] = trust_status
    ctx.setdefault("certified", bool(get_m2_status().get("certified")) and bool(trust_status.get("certified")))
    out = remediate_finding(raw, hooks)
    return {"finding": finding_entry_from_outcome(raw, out, **ctx), "outcome": outcome_summary(out),
            "receipt": out["receipt"], "warnings": warnings}


def run_local_scan_pipeline(
    scan_result: Dict[str, Any],
    *,
    region: str = "ap-south-1",
    marks: Optional[Dict[str, Any]] = None,
    on_progress: Optional[ProgressFn] = None,
    context_out: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Run Attack Graph + MILP + Airlock + T0/T1 + OPA Gate + M2 check on real scanner output.

    `marks`: {node_id: {"crown_jewel": bool|None, "entry": bool|None}} user overrides from the Attack Map.
    `on_progress(stage, progress, counts)`: stages graph, risk, plan, remediate, gate, done.
    """
    opa_bin = find_opa_binary()
    m2_status = get_m2_status()
    ollama = cached_ollama_status()
    policy_dir = get_policy_dir()
    vault_db, vault_key = get_vault_paths()
    clean_marks = _clean_marks(marks)
    resources: List[Dict[str, Any]] = [r for r in (scan_result.get("resources") or []) if isinstance(r, dict)]
    raw_findings: List[Dict[str, Any]] = list(scan_result.get("raw_findings", []) or [])
    scan_source = _scan_source(scan_result)
    pipeline_warnings: List[str] = []

    account_ids: List[str] = [str(a) for a in (scan_result.get("account_ids") or []) if a]
    if not account_ids and scan_result.get("account_id"):
        account_ids = [str(scan_result["account_id"])]
    regions: List[str] = [str(r) for r in (scan_result.get("regions") or []) if r]
    if not regions:
        for row in resources:
            rg = row.get("region")
            if rg and rg not in regions:
                regions.append(str(rg))
        if not regions and scan_result.get("region"):
            regions = [str(scan_result["region"])]

    # 1. Build Attack Graph & Compute PPR + Interdiction via frozen Phase 2/3 modules
    graph_payload: Dict[str, Any] = {"nodes": [], "edges": []}
    interdiction_payload: Dict[str, Any] = {
        "budget": 3,
        "baseline_likelihood": 0.0,
        "residual_likelihood": 0.0,
        "selected_findings": [],
        "edges_interdicted": [],
        "cost_spent": 0,
        "attacker_shortest_path_cost": 0.0,
        "baseline_path_cost": 0.0,
        "selected_fixes": [],
        "pareto_curve": [],
    }
    graph_meta: Dict[str, Any] = {"crown_jewel_source": "fallback_all_buckets", "warnings": []}
    counts: Dict[str, Any] = {"nodes": 0, "edges": 0, "findings": len(raw_findings), "resources": len(resources)}

    session = scan_result.get("session")
    if GRAPH_OK and session is not None:
        node_context = {
            "account_id": account_ids[0] if len(account_ids) == 1 else None,
            "single_account": len(account_ids) == 1,
            "source": scan_source,
        }
        graph_payload, interdiction_payload, graph_meta = _SOLVER_EXECUTOR.submit(
            _compute_graph_and_interdiction, session, resources, clean_marks, on_progress, node_context
        ).result()
        graph_meta["kinds"] = {n["id"]: n["kind"] for n in graph_payload.get("nodes", [])}
        counts.update({"nodes": len(graph_payload["nodes"]), "edges": len(graph_payload["edges"])})
    else:
        if session is not None and not GRAPH_OK:
            pipeline_warnings.append("Attack-graph modules unavailable: graph, risk and plan stages skipped.")
        for stage in ("graph", "risk", "plan"):
            _emit(on_progress, stage, 1.0, counts)
    pipeline_warnings.extend(graph_meta.get("warnings") or [])

    # 2. Remediate, verify, decide: one finding at a time through the Phase 7 pipeline (remediate.pipeline).
    #    Airlock (fail closed) -> T0 template -> T1 local model -> [T2 remote, opt-in] -> rehydrate + compile
    #    -> verification gate (OPA a/c/d + graph risk b + graph principal d) -> M2 decide() -> route.
    graph_ctx = None
    if graph_meta.get("G") is not None:
        graph_ctx = {"G": graph_meta["G"], "entries": graph_meta.get("entries") or [],
                     "crowns": graph_meta.get("crowns") or []}
    hooks, trust_status = build_remediation_hooks(
        graph_ctx=graph_ctx, ollama=ollama, opa_bin=opa_bin, policy_dir=policy_dir,
        vault_paths=(vault_db, vault_key), warnings=pipeline_warnings if raw_findings else None,
    )
    certified = bool(m2_status.get("certified", False)) and bool(trust_status.get("certified"))
    entry_ctx = {"certified": certified, "trust_status": trust_status, "scan_source": scan_source,
                 "account_ids": account_ids}
    dashboard_findings: List[Dict[str, Any]] = []
    receipts: List[Dict[str, Any]] = []
    trust_records: List[Dict[str, Any]] = []
    outcomes: List[Dict[str, Any]] = []
    total = max(1, len(raw_findings))
    _emit(on_progress, "remediate", 0.0, counts)
    for i, raw in enumerate(raw_findings):
        out = remediate_finding(raw, hooks)
        receipts.append(out["receipt"])
        trust_records.append(out["trust_record"])
        dashboard_findings.append(finding_entry_from_outcome(raw, out, **entry_ctx))
        outcomes.append(outcome_summary(out))
        _emit(on_progress, "remediate", (i + 1) / total, counts)
    _emit(on_progress, "remediate", 1.0, counts)
    # the gate runs inside each finding's pipeline above; the stage is kept for the progress contract
    _emit(on_progress, "gate", 0.0, counts)
    _emit(on_progress, "gate", 1.0, counts)
    if context_out is not None:  # for re-remediating one finding later (POST /api/findings/{id}/remediate)
        context_out.update(raw_findings={r["finding_id"]: r for r in raw_findings}, graph_ctx=graph_ctx,
                           entry_ctx=entry_ctx)

    compliance = _build_compliance_summary(dashboard_findings, region=region, resources=resources)
    inventory = _build_inventory(resources, raw_findings, graph_meta)

    warnings: List[str] = []
    for w in list(scan_result.get("scan_warnings") or []) + [
        f"Watchlist permission granted to the scanner identity: {w}" for w in (scan_result.get("watchlist_warnings") or [])
    ] + pipeline_warnings:
        if w and w not in warnings:
            warnings.append(str(w))

    counts["findings"] = len(dashboard_findings)
    _emit(on_progress, "done", 1.0, counts)
    scan_id = f"scan-local-{int(time.time())}"
    return {
        "scan_id": scan_id,
        "scanned_time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source_type": scan_result.get("source_type", "terraform"),
        "target": scan_result.get("target", ""),
        "account_id": scan_result.get("account_id"),
        "account_ids": account_ids,
        "regions": regions,
        "identity": scan_result.get("identity"),
        "opa_used": bool(scan_result.get("opa_used", False)),
        "m2_status": m2_status,
        "ollama_status": ollama,
        "findings": dashboard_findings,
        "compliance": compliance,
        "interdiction": interdiction_payload,
        "graph": graph_payload,
        "receipts": receipts,
        "trust_records": trust_records,
        "remediation_outcomes": outcomes,
        "trust_status": trust_status,
        "breaker_state": trust_status.get("breaker_state"),
        "warnings": warnings,
        "inventory": inventory,
        "crown_jewel_source": graph_meta.get("crown_jewel_source", "fallback_all_buckets"),
        "coverage": scan_result.get("coverage"),
    }
