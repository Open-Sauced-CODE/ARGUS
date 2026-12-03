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
                            "marginal_reduction": round(reduction_total / max(1, len(sel_items)), 3),
                        }
                    )
                b_entry = {
                    "budget": b,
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
                "pareto_curve": pareto,
                "budget_table": budget_table,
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
    }
    return graph_payload, interdiction_payload, meta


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
            }
        )
    return {"nodes": nodes, "edges": edges}


def _build_compliance_summary(findings: List[Dict[str, Any]], region: str) -> List[Dict[str, Any]]:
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
    out: List[Dict[str, Any]] = []
    for rid, name, cat, desc in defs:
        items = buckets[rid]
        active = [f for f in items if f.get("auto_apply_status") not in ("APPROVED", "APPLIED")]
        total = len(items)
        pct = 100 if total == 0 else max(0, int(((total - len(active)) / total) * 100))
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


def run_local_scan_pipeline(
    scan_result: Dict[str, Any],
    *,
    region: str = "ap-south-1",
    marks: Optional[Dict[str, Any]] = None,
    on_progress: Optional[ProgressFn] = None,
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

    # 2. Remediate: Airlock (fail closed) -> T0 template -> T1 local model -> escalate fallback
    vault = None
    airlock_available = AIRLOCK_OK and run_airlock is not None and TokenVault is not None
    if airlock_available:
        try:
            vault = TokenVault(db_path=vault_db, key_path=vault_key)
        except Exception as exc:
            airlock_available = False
            pipeline_warnings.append(f"Privacy vault could not be opened ({type(exc).__name__}); local model tier (T1) disabled.")
    elif raw_findings:
        pipeline_warnings.append("Privacy airlock unavailable: local model tier (T1) disabled; only deterministic templates run.")

    selected_m1 = (
        "argus-m1-sft"
        if ollama.get("argus_sft_ready")
        else ("argus-m1-rft" if ollama.get("argus_rft_ready") else None)
    )
    total = max(1, len(raw_findings))
    states: List[Dict[str, Any]] = []
    _emit(on_progress, "remediate", 0.0, counts)
    for i, raw in enumerate(raw_findings):
        fid = raw["finding_id"]
        rule_id = raw["rule_id"]
        t0 = time.time()

        sanitized = {
            "finding_id": fid,
            "rule_id": rule_id,
            "resource_id": raw.get("resource_id", "RESOURCE_1"),
            "resource_ref": "RESOURCE_1",
            "fields": dict(raw.get("attributes", {})),
        }
        rcpt_obj: Dict[str, Any] = {
            "receipt_id": f"rcpt-{fid}",
            "finding_id": fid,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime()),
            "rule_id": rule_id,
            "projected_fields": dict(raw.get("attributes", {})),
            "tokens": {},
            "scrub_result": {"presidio_hits": 0, "secret_scan_hits": 0},
            "tier_used": "T0 (Deterministic Template)",
            "leaked_to_network": False,
        }

        airlock_error: Optional[str] = None
        if airlock_available and vault is not None:
            try:
                air_record = {
                    "finding_id": fid,
                    "resource_id": raw.get("resource_id", fid),
                    "resource_type": raw.get("resource_type", "AWSS3Bucket"),
                    "attributes": dict(raw.get("attributes", {})),
                }
                san_out, air_rcpt = run_airlock(air_record, rule_id, vault=vault, policy_dir=policy_dir)
                sanitized = san_out
                rcpt_obj["projected_fields"] = air_rcpt.get("projected_fields", {})
                rcpt_obj["tokens"] = air_rcpt.get("tokens", {})
                rcpt_obj["scrub_result"] = air_rcpt.get("scrub_result", {"presidio_hits": 0, "secret_scan_hits": 0})
                rcpt_obj["record_sha256"] = air_rcpt.get("record_sha256")
                rcpt_obj["leaked_to_network"] = bool(air_rcpt.get("leaked_to_network", False))
            except Exception as exc:
                # FAIL CLOSED: nothing that was not sanitized reaches T0/T1; human review instead.
                airlock_error = _airlock_failure_reason(exc)
                rcpt_obj["airlock_error"] = str(exc)
                rcpt_obj["projected_fields"] = {}

        patch_ir = None
        tier_used = "T0"
        generator_model = "deterministic_template"
        if airlock_error is None:
            if T0_OK and t0_match is not None:
                try:
                    patch_ir = t0_match(sanitized)
                except Exception:
                    patch_ir = None
            if (
                patch_ir is None
                and airlock_available
                and T1_OK
                and t1_generate is not None
                and ollama.get("running")
                and selected_m1
            ):
                try:
                    candidates = t1_generate(sanitized, n=1, model=selected_m1)
                    if candidates:
                        patch_ir = candidates[0]
                        tier_used = "T1"
                        generator_model = selected_m1
                except Exception:
                    patch_ir = None

        if patch_ir is None:
            tier_used = "T3"
            generator_model = "human"
            esc_reason = (
                f"airlock_error: {airlock_error}" if airlock_error else f"Requires architect review for {rule_id}"
            )
            patch_ir = {
                "finding_id": fid,
                "resource_ref": sanitized.get("resource_ref", "RESOURCE_1"),
                "ops": [{"op": "escalate", "reason": esc_reason}],
                "rationale_ref": rule_id,
            }
        states.append(
            {
                "raw": raw,
                "sanitized": sanitized,
                "rcpt": rcpt_obj,
                "patch_ir": patch_ir,
                "tier_used": tier_used,
                "generator_model": generator_model,
                "airlock_error": airlock_error,
                "t0": t0,
            }
        )
        _emit(on_progress, "remediate", (i + 1) / total, counts)
    _emit(on_progress, "remediate", 1.0, counts)

    # 3. Verification Gate (OPA). Missing OPA is visible, never treated as "passed".
    gate_can_run = bool(GATE_OK and gate_many is not None and opa_bin)
    if raw_findings and not gate_can_run:
        if not opa_bin:
            pipeline_warnings.append(OPA_MISSING_WARNING)
        else:
            pipeline_warnings.append("Verification gate module unavailable: verification gate skipped")
    certified = bool(m2_status.get("certified", False))
    dashboard_findings: List[Dict[str, Any]] = []
    receipts: List[Dict[str, Any]] = []
    _emit(on_progress, "gate", 0.0, counts)
    for i, st in enumerate(states):
        raw = st["raw"]
        fid = raw["finding_id"]
        rule_id = raw["rule_id"]
        sanitized = st["sanitized"]
        patch_ir = st["patch_ir"]
        tier_used = st["tier_used"]
        generator_model = st["generator_model"]
        rcpt_obj = st["rcpt"]

        gate_passed = True
        gate_outcome = "escalated" if tier_used == "T3" else "fixed"
        gate_reasons: List[str] = []
        if tier_used == "T3":
            gate_status = "NOT_RUN"  # escalated before the gate (no candidate patch or airlock error)
        elif not gate_can_run:
            gate_status = "SKIPPED_NO_OPA"
        else:
            try:
                verdict = gate_many([(sanitized, patch_ir)])[0]
                gate_passed = bool(verdict.passed)
                gate_outcome = verdict.outcome
                gate_reasons = list(verdict.reasons)
                gate_status = "PASSED" if gate_passed else "REJECTED"
            except Exception as exc:
                gate_passed = False
                gate_outcome = "rejected"
                gate_reasons = [f"gate_error: {type(exc).__name__}: {str(exc)[:200]}"]
                gate_status = "REJECTED"

        is_escalated = (gate_outcome == "escalated") or not gate_passed or tier_used == "T3"
        if not gate_passed:
            rej_reason = gate_reasons[0] if gate_reasons else f"OPA verification gate rejected candidate for {rule_id}"
            tier_used = "T3"
            generator_model = "human"
            patch_ir = {
                "finding_id": fid,
                "resource_ref": sanitized.get("resource_ref", "RESOURCE_1"),
                "ops": [
                    {
                        "op": "escalate",
                        "reason": f"Verification Gate rejected candidate ({rej_reason}); escalated for human architect review.",
                    }
                ],
                "rationale_ref": rule_id,
            }
        elif gate_outcome == "escalated" and tier_used != "T3":
            tier_used = "T3"
            generator_model = "human"

        # Strict M2 Certification Guardrail (Phase 7 Handoff)
        # While m2_status['certified'] is False, autonomy MUST stay OFF (never auto-apply).
        auto_apply_status = "ESCALATED" if is_escalated else "NEEDS_APPROVAL"
        status = "ESCALATED" if is_escalated else "NEEDS_REVIEW"
        if st["airlock_error"]:
            reason = f"airlock_error: {st['airlock_error']}"
        elif is_escalated:
            reason = gate_reasons[0] if gate_reasons else f"Escalated {rule_id} for human architect review."
        elif gate_status == "SKIPPED_NO_OPA":
            reason = (
                "Verification gate skipped (OPA not found): this candidate patch was NOT verified. "
                f"Autonomy OFF: awaiting M2 LTT certification ({m2_status.get('message')})"
            )
        else:
            reason = f"Autonomy OFF: awaiting M2 LTT certification ({m2_status.get('message')})"

        latency_ms = round((time.time() - st["t0"]) * 1000, 2)
        rcpt_obj["tier_used"] = (
            "T3 (Security Architect Review Queue)"
            if tier_used == "T3"
            else (f"T1 (Local Ollama {generator_model})" if tier_used == "T1" else "T0 (Deterministic Template)")
        )
        rcpt_obj["gate_status"] = gate_status
        receipts.append(rcpt_obj)

        attrs = raw.get("attributes") or {}
        finding_entry = {
            "finding_id": fid,
            "rule_id": rule_id,
            "rule_title": rule_id,
            "title": f"Remediate {rule_id} on {raw.get('resource_name', raw.get('resource_id'))}",
            "resource_id": sanitized.get("resource_ref", raw.get("resource_id", "RESOURCE_1")),
            "resource_name": raw.get("resource_name", raw.get("resource_id")),
            "resource_type": raw.get("resource_type", "AWSS3Bucket"),
            "severity": "MEDIUM" if raw.get("is_warning") else ("CRITICAL" if "public" in rule_id or "admin" in rule_id or "rule6a" in rule_id else "HIGH"),
            "status": status,
            "auto_apply_status": auto_apply_status,
            "m2_confidence": None,
            "confidence": "n/a",
            "threshold": 0.95,
            "conformal_threshold": 0.95,
            "certified": certified,
            "reason": reason,
            "escalated": is_escalated,
            "tier_used": tier_used,
            "generator_model": generator_model,
            "latency_ms": latency_ms,
            "cost": 2 if is_escalated else 1,
            "source_file": raw.get("source_file"),
            "hcl_before": raw.get("hcl_before"),
            "patch_ir": patch_ir,
            "privacy_receipt_id": rcpt_obj["receipt_id"],
            "source": raw.get("source") or scan_source,
            "account_id": raw.get("account_id") or (account_ids[0] if scan_source == "live" and len(account_ids) == 1 else None),
            "region": raw.get("region") or (attrs.get("region") if isinstance(attrs, dict) else None),
            "resource_address": raw.get("resource_address"),
            "gate_status": gate_status,
            "remediation_status": None,
        }
        if raw.get("plan_file"):
            finding_entry["plan_file"] = raw.get("plan_file")
        finding_entry["diff"] = render_hcl_diff(finding_entry)
        dashboard_findings.append(finding_entry)
        _emit(on_progress, "gate", (i + 1) / max(1, len(states)), counts)
    _emit(on_progress, "gate", 1.0, counts)

    compliance = _build_compliance_summary(dashboard_findings, region=region)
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
        "warnings": warnings,
        "inventory": inventory,
        "crown_jewel_source": graph_meta.get("crown_jewel_source", "fallback_all_buckets"),
    }
