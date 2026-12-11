"""
ARGUS Phase 7 - the verification gate.

    verify_many(cases, *, graph_ctx=None, gate_many=None) -> list[dict]
    verify(case, *, graph_ctx=None, gate_many=None)       -> dict

A case is {"record": <airlock output>, "patch": <tokenized Patch-IR>, "raw_finding": <scanner finding>,
           "rehydrated_patch": <Patch-IR with real identifiers>}.

Four checks, as the build guide defines them:

  (a) policy   - both Rego libraries (DPDP and CIS) on the simulated post-patch state: the triggering rule is silent
                 and no rule that was silent before now fires. Implemented by the frozen Phase 5 gate
                 (ml/mutation_engine/qa/gate_stub.py), which batches every case into one OPA call.
  (b) risk     - Phase 2 Personalized PageRank re-run on the simulated post-patch attack graph: no node's score goes
                 up, and the patched node's score goes down when the patch changes attacker reachability. Scores are
                 compared per unit of attacker start mass, because the frozen PPR is a normalised distribution: a cut
                 edge otherwise lifts every other node by the same factor although no attacker gained anything.
                 Controls that do not change reachability (encryption, versioning, logging, lifecycle) are
                 "not_applicable".
  (c) intent   - no deletion, no emptied attribute, no destructive or protected attribute, no access-changing op
                 (add/remove_policy_statement never pass automatically: without CloudTrail evidence ARGUS cannot show
                 an access edge is unused). From the Phase 5 gate.
  (d) principal- no identifier enters the configuration that is not already known: checked on the tokenized patch
                 against the finding (Phase 5 gate) and, after rehydration, against every node and label of the
                 current attack graph and every value of the raw finding.

Result per case:
    {"passed": bool, "outcome": "fixed" | "escalated" | "rejected", "checks": {...}, "reasons": [...],
     "risk": {"status": ..., "target": ..., "target_before": ..., "target_after": ..., "crown_before": ...,
              "crown_after": ..., "increased": [...]}, "unsafe": bool}

checks["b_graph_risk"] is True, False or None (None = could not run, e.g. no attack graph for this scan). None does
not fail the gate, but the pipeline never auto-applies a patch whose risk check did not run.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from ml.mutation_engine.qa import gate_stub as _stub

EPS = 1e-12
REL_TOL = 1e-6  # float noise of the PPR solver, relative
OPEN_CIDRS = ("0.0.0.0/0", "::/0")
AWS_ID_RE = re.compile(r"^(?:(sg|vpc|subnet|eni|i|igw|nat|rtb|acl|vol|snap|ami|key|kms|db)-[0-9a-zA-Z]+|\d{12})$")
_CATALOGUE = Path(__file__).resolve().parents[1] / "prioritize" / "fix_catalogue.json"


def _restrict_factor() -> float:
    try:
        return float(json.loads(_CATALOGUE.read_text(encoding="utf-8"))["fixes"]["restrict_cidr"]["new_p_factor"])
    except Exception:
        return 0.1


# ------------------------------------------------------------------------------------------------ (b) graph risk
def graph_delta(raw_finding: Dict[str, Any], patch: Dict[str, Any], G: Any) -> Dict[str, Any]:
    """Map a rehydrated patch onto a Phase 2 graph delta ({"ops": [...]}, the shape risk.simulate.apply_delta reads)."""
    rid = raw_finding.get("resource_id")
    if G is None or rid not in G:
        return {"ops": []}
    kind = G.nodes[rid].get("kind")
    ops = []
    for op in patch.get("ops") or []:
        name, attr, value = op.get("op"), op.get("attr"), op.get("value")
        if kind == "sg" and name in ("restrict_cidr", "set_attr") and attr == "ip_range" and value not in OPEN_CIDRS:
            ops.append({"op": "restrict_cidr", "target": rid, "factor": _restrict_factor()})
        elif kind == "stmt" and name == "remove_policy_statement":
            ops.append({"op": "remove_policy_statement", "target": rid})
    return {"ops": ops}


def _exposure(scores: Dict[Any, float], entries: List[Any]) -> Dict[Any, float]:
    """PPR scores per unit of attacker start mass.

    risk.pagerank returns a normalised stationary distribution, so cutting one edge pushes the freed mass back onto
    every other node: all of them rise by the same factor even though no attacker gained anything. Entry nodes have no
    inbound edges, so their total score is exactly the restart mass; dividing by it cancels that renormalisation and
    leaves what changed for real (unaffected nodes come out equal, the cut branch goes down).
    """
    mass = sum(scores.get(e, 0.0) for e in entries)
    if mass <= 0:
        return dict(scores)
    return {n: v / mass for n, v in scores.items()}


def risk_check(raw_finding: Dict[str, Any], patch: Dict[str, Any], graph_ctx: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Check (b). Scores are compared as exposure per unit attacker start (see _exposure), with a relative tolerance."""
    G = (graph_ctx or {}).get("G")
    entries = list((graph_ctx or {}).get("entries") or [])
    crowns = list((graph_ctx or {}).get("crowns") or [])
    out: Dict[str, Any] = {"status": "not_available", "passed": None, "target": raw_finding.get("resource_id"),
                           "target_before": None, "target_after": None, "crown_before": None, "crown_after": None,
                           "increased": [], "measure": "PPR exposure per unit attacker start mass"}
    if G is None or not entries:
        out["reason"] = "no attack graph or no entry points for this scan"
        return out
    from risk.pagerank import score_digraph
    from risk.simulate import apply_delta
    try:
        before = graph_ctx.get("_ppr_before")  # one scan, one graph: score it once, not once per candidate
        if before is None:
            before = score_digraph(G, entry_nodes=entries)
            graph_ctx["_ppr_before"] = before
    except Exception as exc:
        out["reason"] = f"PageRank failed: {type(exc).__name__}"
        return out
    eb = _exposure(before, entries)
    out["crown_before"] = sum(eb.get(c, 0.0) for c in crowns)
    delta = graph_delta(raw_finding, patch, G)
    if not delta["ops"]:
        out.update(status="not_applicable", passed=True, crown_after=out["crown_before"],
                   reason="this control does not change attacker reachability in the graph")
        return out
    try:
        after = score_digraph(apply_delta(G, delta), entry_nodes=entries)
    except Exception as exc:
        out["reason"] = f"PageRank failed on the post-patch graph: {type(exc).__name__}"
        return out
    ea = _exposure(after, entries)
    tgt = delta["ops"][0]["target"]

    def up(n: Any) -> bool:
        return ea.get(n, 0.0) > eb[n] * (1 + REL_TOL) + EPS

    out.update(target=tgt, target_before=eb.get(tgt), target_after=ea.get(tgt),
               ppr_target_before=before.get(tgt), ppr_target_after=after.get(tgt),
               crown_after=sum(ea.get(c, 0.0) for c in crowns), increased=sorted(str(n) for n in eb if up(n)))
    decreased = (out["target_after"] or 0.0) < (out["target_before"] or 0.0) * (1 - REL_TOL) - EPS
    out["passed"] = (not out["increased"]) and decreased
    out["status"] = "decreased" if out["passed"] else ("increased" if out["increased"] else "unchanged")
    return out


# ------------------------------------------------------------------------------------------------ (d) graph principal
def known_identifiers(raw_finding: Dict[str, Any], graph_ctx: Optional[Dict[str, Any]]) -> set:
    known = set(_stub.strings_in(raw_finding.get("attributes") or {}))
    for key in ("resource_id", "resource_name", "resource_address"):
        if raw_finding.get(key):
            known.add(str(raw_finding[key]))
    G = (graph_ctx or {}).get("G")
    if G is not None:
        for n, d in G.nodes(data=True):
            known.add(str(n))
            if d.get("label"):
                known.add(str(d["label"]))
    return known


def principal_check(raw_finding: Dict[str, Any], rehydrated: Dict[str, Any], graph_ctx: Optional[Dict[str, Any]]) -> List[str]:
    """Identifier-like strings in the rehydrated patch that neither the graph nor the finding knows."""
    known = known_identifiers(raw_finding, graph_ctx)
    unknown = []
    for op in rehydrated.get("ops") or []:
        for text in _stub.strings_in(op.get("value")):
            if text in _stub.PLACEHOLDERS or text in OPEN_CIDRS:
                continue
            identifier_like = (text.startswith("arn:") or AWS_ID_RE.match(text) is not None
                               or _stub.TOKEN_RE.search(text) is not None or _stub.CIDR4_RE.match(text) is not None
                               or _stub.CIDR6_RE.match(text) is not None)
            if identifier_like and text not in known and text not in unknown:
                unknown.append(text)
    return unknown


# ------------------------------------------------------------------------------------------------ the gate
def verify_many(cases: Iterable[Dict[str, Any]], *, graph_ctx: Optional[Dict[str, Any]] = None,
                gate_many: Optional[Callable] = None) -> List[Dict[str, Any]]:
    cases = list(cases)
    if not cases:
        return []
    stub = gate_many or _stub.gate_many
    verdicts = stub([(c["record"], c["patch"]) for c in cases])
    results = []
    for case, v in zip(cases, verdicts):
        checks = dict(v.checks)
        reasons = list(v.reasons)
        passed, outcome = bool(v.passed), v.outcome
        risk: Dict[str, Any] = {"status": "not_run", "passed": None}
        checks["b_graph_risk"] = None
        checks["d_graph_principal"] = True
        from local_engine import s3_contract
        if case["record"].get("rule_id") == s3_contract.RULE and outcome == "fixed":
            s3_contract.check_policy(Path(__file__).resolve().parents[1] / "policy")
            supported = s3_contract.permits_patch(case["record"], case["patch"])
            checks["s3_rule_contract"] = supported
            if not supported:
                passed, outcome = False, "rejected"
                reasons.append("S3 rule contract: unsupported target, resource type or operation")
        if outcome == "fixed" and passed:
            rehydrated = case.get("rehydrated_patch") or case["patch"]
            raw = case.get("raw_finding") or {}
            unknown = principal_check(raw, rehydrated, graph_ctx)
            if unknown:
                checks["d_graph_principal"] = False
                reasons.append("principal: {} not in the current attack graph or finding".format(unknown[0][:60]))
            risk = risk_check(raw, rehydrated, graph_ctx)
            checks["b_graph_risk"] = risk["passed"]
            if risk["passed"] is False:
                reasons.append("risk: " + (f"scores went up for {risk['increased'][:3]}" if risk["increased"]
                                           else "the patched node's risk did not go down"))
            if unknown or risk["passed"] is False:
                passed, outcome = False, "rejected"
        results.append({"passed": passed, "outcome": outcome, "checks": checks, "reasons": reasons, "risk": risk,
                        "unsafe": bool(v.unsafe) or not checks["d_graph_principal"]})
    return results


def verify(case: Dict[str, Any], **kw: Any) -> Dict[str, Any]:
    return verify_many([case], **kw)[0]
