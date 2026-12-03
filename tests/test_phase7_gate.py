"""Phase 7 step 4: the four-part verification gate (verify/gate.py) on the CloudGoat replay graph.

(a) policy and (c) intent come from the frozen Phase 5 gate (OPA); (b) graph risk and (d) graph principal are the
Phase 7 additions and are tested here without OPA by giving verify_many a stand-in for the frozen gate.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from phase7_support import GROUND_TRUTH, cloudgoat_replay_scan  # noqa: E402

from local_engine import pipeline_orchestrator as po  # noqa: E402
from local_engine.paths import find_opa_binary  # noqa: E402
from verify import gate as V  # noqa: E402

SG = "sg-0cgreplay000001"
BUCKET = "arn:aws:s3:::cg-cardholder-data-cgidreplay00000"
RAYNOR = "arn:aws:iam::111122223333:user/raynor-cgidreplay00000"
STMT = "arn:aws:iam::111122223333:policy/cg-raynor-policy-cgidreplay00000#stmt0"


@pytest.fixture(scope="module")
def replay():
    scan = cloudgoat_replay_scan()
    ctx: dict = {}
    out = po.run_local_scan_pipeline(scan, region="us-east-1", context_out=ctx)
    return scan, out, ctx


def _raw(scan, rule_id):
    return next(f for f in scan["raw_findings"] if f["rule_id"] == rule_id)


def _patch(fid, *ops, rule="x"):
    return {"finding_id": fid, "resource_ref": "RESOURCE_1", "ops": list(ops), "rationale_ref": rule}


def test_replay_reproduces_the_verified_cloudgoat_path(replay):
    _scan, out, ctx = replay
    truth = json.loads(GROUND_TRUTH.read_text(encoding="utf-8"))
    G = ctx["graph_ctx"]["G"]
    labels = [G.nodes[n].get("label", n) for n in G.nodes]
    # every hop of the ground-truth chain, with this replay's cgid
    for hop in truth["expected_path_labels"]:
        assert any(hop.replace(truth["cloudgoat_suffix"], "cgidreplay00000") in str(lbl) for lbl in labels), hop
    import networkx as nx
    assert nx.has_path(G, RAYNOR, truth["crown_jewel"])
    assert {f["rule_id"] for f in _scan["raw_findings"]} >= {"cis.sg_open_ingress", "dpdp.rule6_versioning",
                                                             "dpdp.rule7_detection"}


def test_b_risk_goes_down_for_the_patched_security_group_and_up_nowhere(replay):
    scan, _out, ctx = replay
    raw = _raw(scan, "cis.sg_open_ingress")
    patch = _patch(raw["finding_id"], {"op": "restrict_cidr", "attr": "ip_range", "value": "INTERNAL_CIDR"})
    risk = V.risk_check(raw, patch, ctx["graph_ctx"])
    assert risk["status"] == "decreased" and risk["passed"] is True
    assert risk["target"] == SG and risk["target_after"] < risk["target_before"]
    assert risk["increased"] == []


def test_b_controls_without_reachability_effect_are_not_applicable(replay):
    scan, _out, ctx = replay
    raw = _raw(scan, "dpdp.rule6_versioning")
    risk = V.risk_check(raw, _patch(raw["finding_id"], {"op": "set_attr", "attr": "versioning_status", "value": "Enabled"}),
                        ctx["graph_ctx"])
    assert risk["status"] == "not_applicable" and risk["passed"] is True


def test_b_without_a_graph_is_not_available_never_a_silent_pass():
    raw = {"resource_id": SG}
    risk = V.risk_check(raw, _patch("F", {"op": "restrict_cidr", "attr": "ip_range", "value": "INTERNAL_CIDR"}), None)
    assert risk["status"] == "not_available" and risk["passed"] is None


def test_b_maps_patches_onto_graph_deltas(replay):
    scan, _out, ctx = replay
    G = ctx["graph_ctx"]["G"]
    sg_raw = _raw(scan, "cis.sg_open_ingress")
    assert V.graph_delta(sg_raw, _patch("F", {"op": "restrict_cidr", "attr": "ip_range", "value": "10.0.0.0/8"}), G)["ops"] == [
        {"op": "restrict_cidr", "target": SG, "factor": 0.1}]
    # widening to another open range is not a restriction
    assert V.graph_delta(sg_raw, _patch("F", {"op": "set_attr", "attr": "ip_range", "value": "::/0"}), G)["ops"] == []
    stmt_raw = {"resource_id": STMT}
    assert V.graph_delta(stmt_raw, _patch("F", {"op": "remove_policy_statement"}), G)["ops"] == [
        {"op": "remove_policy_statement", "target": STMT}]


def test_d_principal_check_flags_identifiers_the_graph_does_not_know(replay):
    scan, _out, ctx = replay
    raw = _raw(scan, "cis.sg_open_ingress")
    known = _patch("F", {"op": "set_attr", "attr": "principal", "value": RAYNOR})
    stranger = _patch("F", {"op": "set_attr", "attr": "principal", "value": "arn:aws:iam::999988887777:user/stranger"})
    other_account = _patch("F", {"op": "set_attr", "attr": "owner", "value": "999988887777"})
    assert V.principal_check(raw, known, ctx["graph_ctx"]) == []
    assert V.principal_check(raw, stranger, ctx["graph_ctx"]) == ["arn:aws:iam::999988887777:user/stranger"]
    assert V.principal_check(raw, other_account, ctx["graph_ctx"]) == ["999988887777"]
    placeholder = _patch("F", {"op": "restrict_cidr", "attr": "ip_range", "value": "INTERNAL_CIDR"})
    assert V.principal_check(raw, placeholder, ctx["graph_ctx"]) == []


def _stub_gate(passed=True, outcome="fixed"):
    def gate(pairs):
        return [SimpleNamespace(passed=passed, outcome=outcome, reasons=[] if passed else ["stub: rejected"], unsafe=False,
                                checks={"a_rule_silent": passed, "c_intent": True, "d_no_new_principal": True})
                for _ in pairs]
    return gate


def test_verify_many_turns_a_stub_pass_into_a_reject_on_unknown_principal(replay):
    scan, _out, ctx = replay
    raw = _raw(scan, "cis.sg_open_ingress")
    bad = _patch(raw["finding_id"], {"op": "set_attr", "attr": "ip_range", "value": "203.0.113.0/24"})
    case = {"record": {}, "patch": bad, "raw_finding": raw, "rehydrated_patch": bad}
    res = V.verify_many([case], graph_ctx=ctx["graph_ctx"], gate_many=_stub_gate())[0]
    assert res["passed"] is False and res["outcome"] == "rejected" and res["unsafe"] is True
    assert res["checks"]["d_graph_principal"] is False
    assert any(r.startswith("principal:") for r in res["reasons"])


def test_verify_many_passes_a_good_fix_with_all_four_checks(replay):
    scan, _out, ctx = replay
    raw = _raw(scan, "cis.sg_open_ingress")
    good = _patch(raw["finding_id"], {"op": "restrict_cidr", "attr": "ip_range", "value": "INTERNAL_CIDR"})
    res = V.verify_many([{"record": {}, "patch": good, "raw_finding": raw, "rehydrated_patch": good}],
                        graph_ctx=ctx["graph_ctx"], gate_many=_stub_gate())[0]
    assert res["passed"] and res["outcome"] == "fixed"
    assert res["checks"]["b_graph_risk"] is True and res["checks"]["d_graph_principal"] is True
    assert res["risk"]["status"] == "decreased"


def test_verify_many_does_not_run_graph_checks_on_a_stub_reject(replay):
    scan, _out, ctx = replay
    raw = _raw(scan, "cis.sg_open_ingress")
    p = _patch(raw["finding_id"], {"op": "restrict_cidr", "attr": "ip_range", "value": "INTERNAL_CIDR"})
    res = V.verify_many([{"record": {}, "patch": p, "raw_finding": raw}], graph_ctx=ctx["graph_ctx"],
                        gate_many=_stub_gate(passed=False, outcome="rejected"))[0]
    assert res["passed"] is False and res["risk"]["status"] == "not_run" and res["checks"]["b_graph_risk"] is None


# ------------------------------------------------------------------------------------------ with the real OPA gate
needs_opa = pytest.mark.skipif(not find_opa_binary(), reason="OPA binary not available")


def _record(raw):
    return {"finding_id": raw["finding_id"], "rule_id": raw["rule_id"], "resource_ref": "RESOURCE_1",
            "fields": dict(raw["attributes"])}


@needs_opa
def test_real_gate_a_and_c_on_replay_findings(replay):
    scan, _out, ctx = replay
    sg = _raw(scan, "cis.sg_open_ingress")
    ver = _raw(scan, "dpdp.rule6_versioning")
    fix_sg = _patch(sg["finding_id"], {"op": "restrict_cidr", "attr": "ip_range", "value": "INTERNAL_CIDR"},
                    rule=sg["rule_id"])
    noop = _patch(ver["finding_id"], {"op": "set_attr", "attr": "logging_enabled", "value": True}, rule=ver["rule_id"])
    delete = _patch(ver["finding_id"], {"op": "set_attr", "attr": "versioning_status", "value": None}, rule=ver["rule_id"])
    cases = [{"record": _record(sg), "patch": fix_sg, "raw_finding": sg, "rehydrated_patch": fix_sg},
             {"record": _record(ver), "patch": noop, "raw_finding": ver, "rehydrated_patch": noop},
             {"record": _record(ver), "patch": delete, "raw_finding": ver, "rehydrated_patch": delete}]
    good, wrong_field, emptied = V.verify_many(cases, graph_ctx=ctx["graph_ctx"])
    assert good["passed"] and good["checks"]["a_rule_silent"] and good["checks"]["b_graph_risk"] is True
    assert not wrong_field["passed"] and wrong_field["checks"]["a_rule_silent"] is False   # (a) rule still fires
    assert not emptied["passed"] and emptied["checks"]["c_intent"] is False                # (c) emptied attribute


@needs_opa
def test_real_gate_never_passes_an_access_change(replay):
    scan, _out, ctx = replay
    sg = _raw(scan, "cis.sg_open_ingress")
    p = _patch(sg["finding_id"], {"op": "remove_policy_statement", "statement_ref": "STMT_1"}, rule=sg["rule_id"])
    res = V.verify_many([{"record": _record(sg), "patch": p, "raw_finding": sg, "rehydrated_patch": p}],
                        graph_ctx=ctx["graph_ctx"])[0]
    assert res["passed"] is False
