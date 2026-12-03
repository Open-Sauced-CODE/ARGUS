"""
ARGUS Phase 7 - the tiered remediation pipeline, one finding end to end.

    remediate_finding(raw_finding, hooks) -> outcome dict

    finding -> run_airlock (Phase 4, fail closed)
            -> T0 templates.match (Phase 5)
            -> on miss: T1 local model (Phase 5; profile-A sampling when M2 is installed, see t1.py)
            -> every candidate: rehydrate via the vault -> compile (remediate.compiler) -> verification gate (verify/)
            -> if no T1 candidate passes and the deployer opted in: T2 remote model (remediate.remote_opt), same checks
            -> M2 confidence + combined Bayes-cost / LTT decision (ml/train_m2/decide.py via trust.py)
            -> route: auto-apply (export plan + rollback, audit) or the human approval queue (T3)
            -> privacy receipt and TrustRecord for every finding, every tier, every outcome

Nothing is ever dropped: every outcome has route "auto_applied", "queued" (a verified candidate waiting for a person)
or "escalated" (no candidate a person can approve as is: airlock failure, no candidate, gate rejection, or an
escalate-only answer).

The candidate the pipeline applies is the FIRST gate-passing fix draft in sample order. Phase 6 calibrated M2 on
exactly that row per input (ml/train_m2/risk/decisions.py), so any other choice would void the LTT guarantee.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from remediate import compiler as C

TIER_LABELS = {"T0": "T0 (Deterministic Template)", "T2": "T2 (Remote model, opt-in)",
               "T3": "T3 (Security Architect Review Queue)"}
T0_NOT_CALIBRATED = "T0 template: outside the M2 calibration contract (M2 scores M1 profile-A drafts only)"


@dataclass
class Hooks:
    airlock: Optional[Callable[[Dict[str, Any], str], Tuple[Dict[str, Any], Dict[str, Any]]]] = None
    rehydrate: Optional[Callable[[Any, Dict[str, str]], Any]] = None
    t0: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, Any]]]] = None
    t1_cohort: Optional[Callable[[Dict[str, Any]], List[Dict[str, Any]]]] = None
    t1_simple: Optional[Callable[[Dict[str, Any]], List[Dict[str, Any]]]] = None
    t1_model: Optional[str] = None
    t2: Optional[Callable[[Dict[str, Any]], List[Dict[str, Any]]]] = None
    gate_many: Optional[Callable] = None
    graph_ctx: Optional[Dict[str, Any]] = None
    engine: Any = None
    breaker_state: str = "CLOSED"
    exports_dir: Optional[Path] = None
    t1_allowed: bool = True
    extra: Dict[str, Any] = field(default_factory=dict)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())


def _escalate_patch(fid: str, ref: str, rule_id: str, reason: str) -> Dict[str, Any]:
    return {"finding_id": fid, "resource_ref": ref, "ops": [{"op": "escalate", "reason": reason[:400]}], "rationale_ref": rule_id}


def _canon(patch: Dict[str, Any]) -> str:
    return json.dumps({"ops": patch.get("ops"), "rationale_ref": patch.get("rationale_ref")}, sort_keys=True)


def _resource(raw: Dict[str, Any]) -> Dict[str, Any]:
    return {"resource_type": raw.get("resource_type"), "resource_id": raw.get("resource_id"),
            "resource_name": raw.get("resource_name"), "resource_address": raw.get("resource_address"),
            "fields": dict(raw.get("attributes") or {})}


def plain_diff(compiled: Optional[Dict[str, Any]], patch: Optional[Dict[str, Any]]) -> List[str]:
    """One line per change, in words a reviewer reads without knowing Patch-IR."""
    lines: List[str] = []
    for ch in (compiled or {}).get("terraform") or []:
        lines.append(f"{ch.get('resource')} ({ch.get('for')}): {ch.get('attr')} {ch.get('before')!r} -> {ch.get('after')!r}")
    if not lines and patch:
        for op in patch.get("ops") or []:
            if op.get("op") == "escalate":
                lines.append("Escalated to a person: " + str(op.get("reason", ""))[:300])
            else:
                lines.append(f"{op.get('op')} {op.get('attr', '')} = {op.get('value')!r}")
    return lines


def _features(row: Dict[str, Any], cohort: List[Dict[str, Any]], rule_id: str) -> Optional[Dict[str, Any]]:
    try:
        from ml.train_m2.features.compute import compute_features
    except Exception:
        return None
    try:
        return compute_features({k: row.get(k) for k in ("content", "tokens", "generator", "sample_idx")},
                                [{k: r.get(k) for k in ("content", "tokens", "generator", "sample_idx")} for r in cohort],
                                {"rule_id": rule_id, "route": "fix"})
    except Exception:
        return None


def remediate_finding(raw: Dict[str, Any], hooks: Hooks) -> Dict[str, Any]:
    t_start = time.time()
    fid, rule_id = raw["finding_id"], raw["rule_id"]
    receipt: Dict[str, Any] = {
        "receipt_id": f"rcpt-{fid}", "finding_id": fid, "timestamp": _now(), "rule_id": rule_id,
        "projected_fields": dict(raw.get("attributes", {})), "tokens": {},
        "scrub_result": {"presidio_hits": 0, "secret_scan_hits": 0}, "tier_used": TIER_LABELS["T0"],
        "leaked_to_network": False,
    }
    sanitized: Dict[str, Any] = {"finding_id": fid, "rule_id": rule_id, "resource_id": raw.get("resource_id", "RESOURCE_1"),
                                 "resource_ref": "RESOURCE_1", "fields": dict(raw.get("attributes", {}))}
    airlock_error: Optional[str] = None
    sanitized_ok = False
    if hooks.airlock is not None:
        try:
            air_record = {"finding_id": fid, "resource_id": raw.get("resource_id", fid),
                          "resource_type": raw.get("resource_type", "AWSS3Bucket"),
                          "attributes": dict(raw.get("attributes", {}))}
            sanitized, air = hooks.airlock(air_record, rule_id)
            sanitized_ok = True
            receipt.update(projected_fields=air.get("projected_fields", {}), tokens=air.get("tokens", {}),
                           scrub_result=air.get("scrub_result", receipt["scrub_result"]),
                           record_sha256=air.get("record_sha256"), leak_check=air.get("leak_check"),
                           leaked_to_network=bool(air.get("leaked_to_network", False)))
        except Exception as exc:  # FAIL CLOSED: nothing unsanitized reaches any tier
            msg = str(exc).strip().splitlines()[0] if str(exc).strip() else ""
            airlock_error = (f"{type(exc).__name__}: {msg}"[:300]) if msg else type(exc).__name__
            receipt["airlock_error"] = str(exc)
            receipt["projected_fields"] = {}
    ref = sanitized.get("resource_ref", "RESOURCE_1")

    def rehydrate(patch: Dict[str, Any]) -> Dict[str, Any]:
        if hooks.rehydrate is None or not receipt.get("tokens"):
            return patch
        return hooks.rehydrate(patch, receipt["tokens"])

    # ---------------------------------------------------------------- candidates, tier by tier
    tier, generator_model = "T3", "human"
    gate_status, gate_result = "NOT_RUN", None
    chosen: Optional[Dict[str, Any]] = None
    chosen_row: Optional[Dict[str, Any]] = None
    cohort: List[Dict[str, Any]] = []
    considered = 0
    escalate_reason: Optional[str] = f"airlock_error: {airlock_error}" if airlock_error else None
    last_reasons: List[str] = []

    def run_gate(tier_name: str, drafts: List[Tuple[Dict[str, Any], Optional[Dict[str, Any]]]]) -> bool:
        """Gate the drafts in sample order; keep the first passing fix (or a passing escalate if no fix passes)."""
        nonlocal chosen, chosen_row, tier, gate_status, gate_result, considered, last_reasons
        seen, cases, meta = set(), [], []
        for patch, row in drafts:
            key = _canon(patch)
            if key in seen:
                continue
            seen.add(key)
            cases.append({"record": sanitized, "patch": patch, "raw_finding": raw, "rehydrated_patch": rehydrate(patch)})
            meta.append((patch, row))
        considered += len(cases)
        if not cases:
            return False
        if hooks.gate_many is None:  # OPA missing: visible, never treated as passed
            fixes = [(p, r) for p, r in meta if not C.is_escalate_only(p)]
            patch, row = fixes[0] if fixes else meta[0]
            chosen, chosen_row, tier, gate_result = patch, row, tier_name, None
            # an escalate-only answer needs no verification: it goes to a person either way
            gate_status = "SKIPPED_NO_OPA" if fixes else "NOT_RUN"
            return True
        from verify.gate import verify_many
        try:
            results = verify_many(cases, graph_ctx=hooks.graph_ctx, gate_many=hooks.gate_many)
        except Exception as exc:
            last_reasons = [f"gate_error: {type(exc).__name__}: {str(exc)[:200]}"]
            gate_status = "REJECTED"
            return False
        escalate_pick = None
        for (patch, row), res in zip(meta, results):
            if res["passed"] and res["outcome"] == "fixed":
                chosen, chosen_row, tier, gate_status, gate_result = patch, row, tier_name, "PASSED", res
                return True
            if res["passed"] and res["outcome"] == "escalated" and escalate_pick is None:
                escalate_pick = (patch, row, res)
            if not res["passed"] and not last_reasons:
                last_reasons = list(res["reasons"]) or ["verification gate rejected the candidate"]
        if escalate_pick is not None:
            chosen, chosen_row, gate_result = escalate_pick
            tier, gate_status = tier_name, "PASSED"
            return True
        gate_status = "REJECTED"
        return False

    if airlock_error is None:
        if hooks.t0 is not None:
            try:
                p0 = hooks.t0(sanitized)
            except Exception:
                p0 = None
            if p0 is not None and run_gate("T0", [(p0, None)]):
                generator_model = "deterministic_template"
        if chosen is None and hooks.t1_allowed and sanitized_ok:
            drafts: List[Tuple[Dict[str, Any], Optional[Dict[str, Any]]]] = []
            try:
                if hooks.t1_cohort is not None:
                    cohort = hooks.t1_cohort(sanitized) or []
                    drafts = [(r["patch"], r) for r in sorted(cohort, key=lambda r: r["sample_idx"]) if r.get("patch")]
                elif hooks.t1_simple is not None:
                    drafts = [(p, None) for p in (hooks.t1_simple(sanitized) or [])]
            except Exception:
                drafts = []
            if run_gate("T1", drafts):
                generator_model = hooks.t1_model or "argus-m1"
        if chosen is None and hooks.t2 is not None and sanitized_ok:
            try:
                remote = hooks.t2(sanitized) or []
                receipt["leaked_to_network"] = True  # the sanitized record left the machine
            except Exception:
                remote = []
            if run_gate("T2", [(p, None) for p in remote]):
                generator_model = "remote"

    if chosen is None:
        tier, generator_model = "T3", "human"
        if escalate_reason is None:
            escalate_reason = (f"Verification Gate rejected every candidate ({last_reasons[0]}); escalated for human "
                               f"architect review." if last_reasons else f"Requires architect review for {rule_id}")
        chosen = _escalate_patch(fid, ref, rule_id, escalate_reason)
        if gate_status not in ("REJECTED",):
            gate_status = "NOT_RUN"

    escalated_only = C.is_escalate_only(chosen)
    rehydrated = rehydrate(chosen)
    compiled = None
    if not escalated_only:
        try:
            compiled = C.compile_patch(rehydrated, _resource(raw))
        except C.CompileError as exc:
            compiled = {"compilable": False, "notes": [str(exc)], "requires_input": []}

    # ---------------------------------------------------------------- decision
    engine = hooks.engine
    extra: List[str] = []
    if gate_status == "SKIPPED_NO_OPA":
        extra.append("Verification gate skipped (OPA not found): this candidate patch was NOT verified")
    if tier == "T0":
        extra.append(T0_NOT_CALIBRATED)
    if tier == "T2":
        extra.append("T2 remote draft: outside the M2 calibration contract")
    ok, why = C.auto_applicable(compiled)
    if not escalated_only and not ok:
        extra.append("not auto-applicable: " + why)
    if gate_result is not None and gate_result["checks"].get("b_graph_risk") is None and not escalated_only:
        extra.append("graph risk check did not run for this scan")
    features = _features(chosen_row, cohort, rule_id) if (tier == "T1" and chosen_row is not None) else None
    gate_passed = gate_status == "PASSED"
    # decide() sees "gate failed" only for a real rejection; an unverified (OPA missing) candidate goes on with the
    # "NOT verified" fact in `extra`, which forces human review; an escalation that never needed the gate is not a fail
    decide_gate_ok = gate_status in ("PASSED", "SKIPPED_NO_OPA") or (gate_status == "NOT_RUN" and escalated_only)
    if engine is None:  # no engine wired: same fail-closed shape
        from remediate.pipeline.trust import TrustEngine
        engine = TrustEngine()
    decision = engine.decide(features, gate_passed=decide_gate_ok, escalated_only=escalated_only,
                             breaker=hooks.breaker_state, reasons_extra=extra)

    # ---------------------------------------------------------------- route
    applied = None
    if decision["action"] == "auto_apply" and hooks.exports_dir is not None and tier == "T1":
        route = "auto_applied"
    elif escalated_only or tier == "T3" or decision["action"] == "reject":
        route = "escalated"
    else:
        route = "queued"

    if airlock_error:
        reason = f"airlock_error: {airlock_error}"
    elif route == "escalated":
        reason = (escalate_reason or (chosen["ops"][0].get("reason") if chosen.get("ops") else None)
                  or f"Escalated {rule_id} for human architect review.")
    elif route == "auto_applied":
        reason = "Auto-applied: " + "; ".join(decision["reasons"])
    else:
        reason = "; ".join(decision["reasons"])

    receipt["tier_used"] = (TIER_LABELS["T3"] if tier == "T3" else
                            (f"T1 (Local Ollama {generator_model})" if tier == "T1" else TIER_LABELS[tier]))
    receipt["gate_status"] = gate_status

    record_id = f"tr-{fid}-{uuid.uuid4().hex[:10]}"
    risk = (gate_result or {}).get("risk") or {}
    outcome: Dict[str, Any] = {
        "finding_id": fid, "rule_id": rule_id, "resource_ref": ref, "tier_used": tier, "generator_model": generator_model,
        "candidate": chosen, "rehydrated_patch": rehydrated, "candidates_considered": considered,
        "gate": {"status": gate_status, "passed": gate_passed, "outcome": (gate_result or {}).get("outcome"),
                 "checks": (gate_result or {}).get("checks"), "reasons": (gate_result or {}).get("reasons") or last_reasons,
                 "risk": risk},
        "compiled": compiled, "decision": decision, "route": route, "reason": reason, "airlock_error": airlock_error,
        "escalated": route == "escalated", "receipt": receipt, "trust_record_id": record_id,
        "risk_delta": {"target": risk.get("target"), "before": risk.get("target_before"), "after": risk.get("target_after"),
                       "crown_before": risk.get("crown_before"), "crown_after": risk.get("crown_after"),
                       "status": risk.get("status")},
        "plain_diff": plain_diff(compiled, chosen),
    }
    if route == "auto_applied":
        from remediate.pipeline.applier import export_change
        try:
            applied = export_change(outcome, hooks.exports_dir)
        except Exception as exc:  # the change could not be delivered: a person takes over
            route = outcome["route"] = "queued"
            outcome["reason"] = f"auto-apply export failed ({type(exc).__name__}); queued for a person"
        outcome["applied"] = applied
    else:
        outcome["applied"] = None

    context = {"finding_id": fid, "rule_id": rule_id, "tier": tier, "route": outcome["route"], "gate_status": gate_status,
               "resource_type": raw.get("resource_type"), "account_id": raw.get("account_id"),
               "region": raw.get("region") or (raw.get("attributes") or {}).get("region"),
               "source": raw.get("source"), "receipt_id": receipt["receipt_id"],
               "patch_sha": (compiled or {}).get("patch_sha"), "candidates_considered": considered}
    outcome["trust_record"] = engine.trust_record(decision, context, record_id)
    outcome["latency_ms"] = round((time.time() - t_start) * 1000, 2)
    return outcome
