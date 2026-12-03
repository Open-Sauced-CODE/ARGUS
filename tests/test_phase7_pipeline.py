"""Phase 7 steps 3, 7, 8, 10: the tiered pipeline end to end.

Every finding of every testbed (sample Terraform, sample Terraform plan, the CloudGoat replay) ends auto_applied,
queued or escalated - never dropped - with a privacy receipt and a TrustRecord. The certified path is driven with a
toy M2 (tests/phase7_support.py) because the real artifact is not shipped; while it is absent nothing auto-applies.
"""

from __future__ import annotations

import json
import socket
import sys
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from phase7_support import ROOT, VERSIONING_FIX, build_toy_m2, cloudgoat_replay_scan, cohort_rows  # noqa: E402

from local_engine import pipeline_orchestrator as po  # noqa: E402
from local_engine.paths import find_opa_binary  # noqa: E402
from local_engine.scanners.terraform_scanner import scan_terraform_directory  # noqa: E402
from local_engine.scanners.tfplan_scanner import scan_terraform_plan  # noqa: E402
from remediate.pipeline import trust as trust_mod  # noqa: E402

ROUTES = {"auto_applied", "queued", "escalated"}
needs_opa = pytest.mark.skipif(not find_opa_binary(), reason="OPA binary not available")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Own data dir (vault, exports, breaker) and no Ollama, so the run is offline and repeatable."""
    monkeypatch.setenv("ARGUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("ARGUS_T2_ENABLED", raising=False)
    monkeypatch.setattr(po, "cached_ollama_status", lambda *a, **k: {"running": False})
    trust_mod.reset_engine()
    yield
    trust_mod.reset_engine()


def _scans():
    return {
        "sample_dpdp_infra": lambda: scan_terraform_directory(str(ROOT / "testbeds" / "sample_dpdp_infra")),
        "sample_tfplan": lambda: scan_terraform_plan(str(ROOT / "testbeds" / "sample_tfplan" / "plan.json")),
        "cloudgoat_replay": cloudgoat_replay_scan,
    }


@pytest.mark.parametrize("name", list(_scans()))
def test_every_finding_is_routed_never_dropped(name):
    scan = _scans()[name]()
    assert scan["raw_findings"], f"{name} produced no findings"
    out = po.run_local_scan_pipeline(scan, region="ap-south-1")
    findings = out["findings"]
    assert [f["finding_id"] for f in findings] == [r["finding_id"] for r in scan["raw_findings"]]
    rcpts = {r["receipt_id"]: r for r in out["receipts"]}
    records = {r["record_id"]: r for r in out["trust_records"]}
    assert len(rcpts) == len(records) == len(findings)
    for f in findings:
        assert f["route"] in ROUTES
        assert f["auto_apply_status"] == {"auto_applied": "APPLIED", "queued": "NEEDS_APPROVAL",
                                          "escalated": "ESCALATED"}[f["route"]]
        assert f["privacy_receipt_id"] in rcpts and rcpts[f["privacy_receipt_id"]]["finding_id"] == f["finding_id"]
        rec = records[f["trust_record_id"]]
        assert rec["context"]["finding_id"] == f["finding_id"] and rec["context"]["route"] == f["route"]
        assert rec["decision"]["action"] == f["decision"]
        assert f["reason"]
        # the real M2 artifact is not installed: autonomy stays off for every finding
        assert f["route"] != "auto_applied" and f["autonomy"] == "OFF"
        assert f["decision"] in ("human_review", "reject")
        if f["route"] == "queued":
            assert f["gate_status"] in ("PASSED", "SKIPPED_NO_OPA") and f["plain_diff"]
        if f["gate_status"] == "REJECTED":
            assert f["route"] == "escalated" and f["decision"] == "reject"
    assert out["trust_status"]["banner"] == "Autonomous Apply: Disabled (Awaiting Certification)"


def test_receipts_never_carry_real_identifiers_to_a_tier():
    scan = _scans()["sample_dpdp_infra"]()
    out = po.run_local_scan_pipeline(scan, region="ap-south-1")
    blob = json.dumps(out["receipts"])
    assert "swasthya-demo-citizen-kyc-pii" not in blob
    assert all(r["leaked_to_network"] is False for r in out["receipts"])


def test_full_pipeline_makes_no_network_call_with_t2_off(monkeypatch):
    attempts = []

    def refuse(*a, **k):
        attempts.append(a)
        raise AssertionError("network call attempted")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    out = po.run_local_scan_pipeline(_scans()["sample_dpdp_infra"](), region="ap-south-1")
    assert attempts == [] and out["findings"]
    assert not any("T2 remote tier is ON" in w for w in out["warnings"])


# ------------------------------------------------------------------------------------------ T1 cohort paths
def _fix_cohort(rule_id, fix):
    def sampler(sanitized, model, host=None, **_k):
        if sanitized["rule_id"] != rule_id:
            return []
        patch = {"finding_id": sanitized["finding_id"], "resource_ref": sanitized.get("resource_ref", "RESOURCE_1"),
                 "ops": [fix], "rationale_ref": rule_id}
        return cohort_rows(patch)
    return sampler


def _enable_t1(monkeypatch, sampler, simple=None):
    monkeypatch.setattr(po, "cached_ollama_status", lambda *a, **k: {"running": True, "argus_sft_ready": True})
    monkeypatch.setattr(po, "T1_OK", True)
    monkeypatch.setattr(po, "t1_generate", simple or (lambda s, n=1, model=None: []))
    real_t0 = po.t0_match
    # no template for versioning: the finding has to go through the local model (T1)
    monkeypatch.setattr(po, "t0_match", lambda s: None if s["rule_id"] == "dpdp.rule6_versioning" else real_t0(s))
    import remediate.pipeline.t1 as t1_mod
    monkeypatch.setattr(t1_mod, "sample_profile_a", sampler)


@pytest.fixture
def certified_toy(tmp_path, monkeypatch):
    # trained on the draft the pipeline really sees: the airlock tokenizes the bucket name to BUCKET_1
    patch = {"finding_id": "F-TF-005", "resource_ref": "BUCKET_1", "ops": [VERSIONING_FIX],
             "rationale_ref": "dpdp.rule6_versioning"}
    cfg = build_toy_m2(tmp_path / "m2", rule_id="dpdp.rule6_versioning", patch=patch)
    engine = trust_mod.TrustEngine(root=tmp_path / "m2", config_path=cfg).load()
    monkeypatch.setattr(trust_mod, "get_engine", lambda: engine)
    return engine


@needs_opa
def test_certified_confident_verified_t1_fix_is_auto_applied_with_rollback(certified_toy, monkeypatch, tmp_path):
    _enable_t1(monkeypatch, _fix_cohort("dpdp.rule6_versioning", VERSIONING_FIX))
    out = po.run_local_scan_pipeline(_scans()["sample_dpdp_infra"](), region="ap-south-1")
    by_id = {f["finding_id"]: f for f in out["findings"]}
    f = by_id["F-TF-005"]
    assert f["route"] == "auto_applied" and f["auto_apply_status"] == "APPLIED" and f["remediation_status"] == "APPLIED"
    assert f["tier_used"] == "T1" and f["gate_status"] == "PASSED" and f["decision"] == "auto_apply"
    assert f["m2_confidence"] >= 0.95 and f["threshold_used"] == pytest.approx(0.95) and f["top_contributors"]
    assert f["gate_checks"]["a_rule_silent"] and f["gate_checks"]["b_graph_risk"] is True
    plan = json.loads(Path(f["applied"]["plan"]).read_text(encoding="utf-8"))
    rollback = json.loads(Path(f["applied"]["rollback"]).read_text(encoding="utf-8"))
    assert plan["boto3"][0]["operation"] == "put_bucket_versioning"
    assert plan["boto3"][0]["params"]["Bucket"] == "swasthya-demo-citizen-kyc-pii"     # rehydrated from the vault
    assert rollback["inverse_patch"]["ops"] == [{"op": "set_attr", "attr": "versioning_status", "value": "Suspended"}]
    assert plan["trust_record_id"] == f["trust_record_id"]
    # T0 templates sit outside M2's calibration contract: certified or not, a person approves them
    for other in out["findings"]:
        if other["finding_id"] != "F-TF-005":
            assert other["route"] != "auto_applied"
            if other["tier_used"] == "T0":
                assert any("outside the M2 calibration contract" in r for r in other["decision_reasons"])


@needs_opa
def test_open_breaker_keeps_the_same_fix_with_a_person(certified_toy, monkeypatch, tmp_path):
    from remediate.pipeline.breaker import default_breaker

    b = default_breaker()
    b.record_outcome(False, finding_id="earlier", severe=True)
    _enable_t1(monkeypatch, _fix_cohort("dpdp.rule6_versioning", VERSIONING_FIX))
    out = po.run_local_scan_pipeline(_scans()["sample_dpdp_infra"](), region="ap-south-1")
    f = next(x for x in out["findings"] if x["finding_id"] == "F-TF-005")
    assert f["route"] == "queued" and f["breaker_state"] == "OPEN"
    assert "drift breaker is not closed" in f["decision_reasons"]


@needs_opa
def test_t1_fix_that_fails_the_gate_is_escalated_with_the_reason(monkeypatch):
    wrong = {"op": "set_attr", "attr": "logging_enabled", "value": True}     # leaves the versioning rule firing

    def simple(s, n=1, model=None):  # M2 not installed: T1 asks the local model for one draft
        if s["rule_id"] != "dpdp.rule6_versioning":
            return []
        return [{"finding_id": s["finding_id"], "resource_ref": s["resource_ref"], "ops": [wrong],
                 "rationale_ref": s["rule_id"]}]

    _enable_t1(monkeypatch, _fix_cohort("none", wrong), simple=simple)
    out = po.run_local_scan_pipeline(_scans()["sample_dpdp_infra"](), region="ap-south-1")
    f = next(x for x in out["findings"] if x["finding_id"] == "F-TF-005")
    assert f["route"] == "escalated" and f["gate_status"] == "REJECTED" and f["decision"] == "reject"
    assert "Verification Gate rejected" in f["reason"] and f["candidates_considered"] == 1


@needs_opa
def test_first_gate_passing_draft_in_sample_order_is_the_one_applied(certified_toy, monkeypatch):
    def sampler(sanitized, model, host=None, **_k):
        if sanitized["rule_id"] != "dpdp.rule6_versioning":
            return []
        base = {"finding_id": sanitized["finding_id"], "resource_ref": sanitized["resource_ref"],
                "rationale_ref": "dpdp.rule6_versioning"}
        bad = cohort_rows({**base, "ops": [{"op": "set_attr", "attr": "logging_enabled", "value": True}]})
        good = cohort_rows({**base, "ops": [VERSIONING_FIX]})
        return bad[:3] + [dict(r, sample_idx=i) for i, r in enumerate(good[:5], start=3)]

    _enable_t1(monkeypatch, sampler)  # certified_toy makes M2 usable, so the 8-draft cohort sampler is used
    out = po.run_local_scan_pipeline(_scans()["sample_dpdp_infra"](), region="ap-south-1")
    f = next(x for x in out["findings"] if x["finding_id"] == "F-TF-005")
    assert f["gate_status"] == "PASSED" and f["patch_ir"]["ops"] == [VERSIONING_FIX]
    assert f["candidates_considered"] == 2                                   # identical drafts are gated once


@needs_opa
def test_t2_runs_only_when_enabled_and_marks_the_receipt(monkeypatch):
    from remediate import remote_opt

    calls = []

    def fake_generate(sanitized, n=1, env=None, transport=None):
        calls.append(sanitized["finding_id"])
        return [{"finding_id": sanitized["finding_id"], "resource_ref": sanitized["resource_ref"], "ops": [VERSIONING_FIX],
                 "rationale_ref": sanitized["rule_id"]}] if sanitized["rule_id"] == "dpdp.rule6_versioning" else []

    monkeypatch.setattr(remote_opt, "generate", fake_generate)
    _enable_t1(monkeypatch, _fix_cohort("none", VERSIONING_FIX))           # T1 produces nothing
    out_off = po.run_local_scan_pipeline(_scans()["sample_dpdp_infra"](), region="ap-south-1")
    assert calls == []
    assert next(x for x in out_off["findings"] if x["finding_id"] == "F-TF-005")["route"] == "escalated"

    monkeypatch.setenv("ARGUS_T2_ENABLED", "true")
    out = po.run_local_scan_pipeline(_scans()["sample_dpdp_infra"](), region="ap-south-1")
    f = next(x for x in out["findings"] if x["finding_id"] == "F-TF-005")
    rcpt = next(r for r in out["receipts"] if r["receipt_id"] == f["privacy_receipt_id"])
    assert f["tier_used"] == "T2" and f["route"] == "queued" and rcpt["leaked_to_network"] is True
    assert any("T2 remote draft" in r for r in f["decision_reasons"])
    assert any("T2 remote tier is ON" in w for w in out["warnings"])


def test_remediate_single_finding_matches_the_scan_path():
    scan = _scans()["cloudgoat_replay"]()
    ctx: dict = {}
    out = po.run_local_scan_pipeline(scan, region="us-east-1", context_out=ctx)
    fid = out["findings"][0]["finding_id"]
    again = po.remediate_single_finding(ctx["raw_findings"][fid], graph_ctx=ctx["graph_ctx"], entry_ctx=ctx["entry_ctx"])
    before = out["findings"][0]
    for key in ("route", "tier_used", "gate_status", "decision", "patch_ir", "plain_diff"):
        assert again["finding"][key] == before[key], key
    assert again["finding"]["trust_record_id"] != before["trust_record_id"]   # a new decision, a new record
