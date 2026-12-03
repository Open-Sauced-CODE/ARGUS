"""Functional tests for run_local_scan_pipeline (contract section 1.3).

Covers tag-based crown jewels and the explicit fallback warning, exposure-based entry points,
user marks, on_progress stages, the airlock failing closed, gate visibility (SKIPPED_NO_OPA /
NOT_RUN) and the new finding / return fields.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import local_engine.pipeline_orchestrator as po
from local_engine.paths import find_opa_binary
from local_engine.scanners.terraform_scanner import scan_terraform_directory
from local_engine.scanners.tfplan_scanner import scan_terraform_plan

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PLAN = REPO_ROOT / "testbeds" / "sample_tfplan" / "plan.json"
SAMPLE_TF = REPO_ROOT / "testbeds" / "sample_dpdp_infra"

WEB_ROLE = "arn:aws:iam::local:role/acme-web-role"
LAMBDA_ROLE = "arn:aws:iam::local:role/acme-reports-lambda-role"
CUSTOMER_BUCKET = "arn:aws:s3:::acme-customer-records-prod"
AUDIT_BUCKET = "arn:aws:s3:::acme-audit-logs-0"
KYC_BUCKET = "arn:aws:s3:::swasthya-demo-citizen-kyc-pii"
APP_ROLE = "arn:aws:iam::local:role/app-deployer-role"


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGUS_DATA_DIR", str(tmp_path / "argus_data"))


@pytest.fixture(scope="module")
def plan_scan():
    return scan_terraform_plan(SAMPLE_PLAN, approved_regions=["ap-south-1"], use_opa=False)


@pytest.fixture(scope="module")
def tf_scan():
    return scan_terraform_directory(SAMPLE_TF, approved_regions=["ap-south-1"], use_opa=False)


def _nodes(pipe):
    return {n["id"]: n for n in pipe["graph"]["nodes"]}


def test_plan_pipeline_tags_exposure_inventory_and_progress(plan_scan):
    events = []
    pipe = po.run_local_scan_pipeline(
        plan_scan, region="ap-south-1", on_progress=lambda s, p, c: events.append((s, p, dict(c)))
    )

    # Stages arrive in the contract order, progress stays within 0..1.
    order = []
    for stage, _p, _c in events:
        if not order or order[-1] != stage:
            order.append(stage)
    assert order == ["graph", "risk", "plan", "remediate", "gate", "done"]
    assert all(0.0 <= p <= 1.0 for _s, p, _c in events)
    assert events[-1][0] == "done" and events[-1][1] == 1.0
    final_counts = events[-1][2]
    assert final_counts["findings"] == len(pipe["findings"])
    assert final_counts["nodes"] == len(pipe["graph"]["nodes"]) and final_counts["edges"] == len(pipe["graph"]["edges"])

    # Crown jewels come from DataClassification tags: no fallback, untagged buckets are not jewels.
    assert pipe["crown_jewel_source"] == "tags"
    assert po.CROWN_FALLBACK_WARNING not in pipe["warnings"]
    nodes = _nodes(pipe)
    assert nodes[CUSTOMER_BUCKET]["isCrownJewel"] is True
    assert any("DataClassification=personal" in r for r in nodes[CUSTOMER_BUCKET]["details"]["crown_jewel_reasons"])
    assert nodes[AUDIT_BUCKET]["isCrownJewel"] is False
    assert nodes[CUSTOMER_BUCKET]["details"]["data_class"] == "personal"
    assert nodes[CUSTOMER_BUCKET]["details"]["source"] == "iac"
    assert nodes[CUSTOMER_BUCKET]["details"]["tags"]["Owner"] == "payments"

    # Entry points: public EC2 instance -> instance-profile role; public Lambda URL -> execution role.
    assert nodes[WEB_ROLE]["isEntry"] is True
    assert any("public IP" in r for r in nodes[WEB_ROLE]["details"]["entry_reasons"])
    assert nodes[LAMBDA_ROLE]["isEntry"] is True
    assert any("function URL" in r for r in nodes[LAMBDA_ROLE]["details"]["entry_reasons"])
    assert nodes["INTERNET"]["isEntry"] is True
    assert pipe["interdiction"]["baseline_likelihood"] > 0.0

    # New finding fields.
    for f in pipe["findings"]:
        assert f["source"] == "iac"
        assert f["resource_address"]
        assert f["remediation_status"] is None
        assert f["gate_status"] in po.GATE_STATUSES
        assert "account_id" in f and "region" in f
        if f["tier_used"] == "T3" and f["gate_status"] == "NOT_RUN":
            assert f["auto_apply_status"] == "ESCALATED"
    lifecycle = next(f for f in pipe["findings"] if f["rule_id"] == "dpdp.rule8_lifecycle")
    assert lifecycle["region"] == "ap-south-1"
    assert lifecycle["resource_address"] == "aws_s3_bucket.customer_records"

    # Inventory rows join resources with graph roles, findings and risk.
    inv = {r["address"]: r for r in pipe["inventory"]}
    assert len(pipe["inventory"]) == len(plan_scan["resources"])
    bucket_row = inv["aws_s3_bucket.customer_records"]
    assert bucket_row["kind"] == "bucket" and bucket_row["is_crown_jewel"] is True
    assert bucket_row["findings_count"] >= 3 and bucket_row["risk"] is not None
    assert inv["aws_instance.web"]["is_entry"] is True and inv["aws_instance.web"]["node_id"] is None
    assert inv["aws_iam_role.web"]["is_entry"] is True and inv["aws_iam_role.web"]["kind"] == "role"
    assert inv["aws_db_instance.ledger"]["findings_count"] == 1
    assert inv["aws_s3_bucket_versioning.customer_records"]["findings_count"] == 0

    assert pipe["account_ids"] == []
    assert pipe["regions"] == ["ap-south-1"]
    for key in ("scan_id", "findings", "compliance", "interdiction", "graph", "receipts", "m2_status"):
        assert key in pipe


def test_untagged_scan_falls_back_to_every_bucket_with_warning(tf_scan):
    pipe = po.run_local_scan_pipeline(tf_scan, region="ap-south-1")
    assert pipe["crown_jewel_source"] == "fallback_all_buckets"
    assert po.CROWN_FALLBACK_WARNING in pipe["warnings"]
    assert _nodes(pipe)[KYC_BUCKET]["isCrownJewel"] is True


def test_marks_override_crown_jewels_and_entries(tf_scan):
    marks = {
        KYC_BUCKET: {"crown_jewel": False, "entry": None},
        APP_ROLE: {"crown_jewel": True, "entry": None},
        "INTERNET": {"crown_jewel": None, "entry": False},
        "arn:aws:s3:::bucket-that-is-gone": {"crown_jewel": True},
    }
    pipe = po.run_local_scan_pipeline(tf_scan, region="ap-south-1", marks=marks)
    nodes = _nodes(pipe)
    assert pipe["crown_jewel_source"] == "marks"
    assert po.CROWN_FALLBACK_WARNING not in pipe["warnings"]
    assert nodes[KYC_BUCKET]["isCrownJewel"] is False
    assert nodes[APP_ROLE]["isCrownJewel"] is True
    assert "marked as crown jewel" in nodes[APP_ROLE]["details"]["crown_jewel_reasons"]
    assert nodes["INTERNET"]["isEntry"] is False
    assert nodes[KYC_BUCKET]["details"]["mark"] == {"crown_jewel": False, "entry": None}
    assert any("not in this scan" in w for w in pipe["warnings"])

    # An entry mark adds a seed; a crown-jewel mark of False beats the tag/personal-data rule.
    pipe2 = po.run_local_scan_pipeline(tf_scan, region="ap-south-1", marks={APP_ROLE: {"entry": True}})
    assert _nodes(pipe2)[APP_ROLE]["isEntry"] is True
    assert "marked as entry point" in _nodes(pipe2)[APP_ROLE]["details"]["entry_reasons"]


def test_airlock_failure_fails_closed(tf_scan, monkeypatch):
    calls = {"t0": 0, "t1": 0}

    def boom(*_a, **_k):
        raise RuntimeError("leak-check blocked token")

    class _Vault:
        def __init__(self, *a, **k):
            pass

    def t0(_s):
        calls["t0"] += 1
        return None

    def t1(*_a, **_k):
        calls["t1"] += 1
        return []

    monkeypatch.setattr(po, "AIRLOCK_OK", True)
    monkeypatch.setattr(po, "TokenVault", _Vault)
    monkeypatch.setattr(po, "run_airlock", boom)
    monkeypatch.setattr(po, "t0_match", t0)
    monkeypatch.setattr(po, "t1_generate", t1)
    monkeypatch.setattr(po, "T1_OK", True)
    monkeypatch.setattr(po, "cached_ollama_status", lambda *a, **k: {"running": True, "argus_sft_ready": True})

    pipe = po.run_local_scan_pipeline(tf_scan, region="ap-south-1")
    assert pipe["findings"]
    assert calls == {"t0": 0, "t1": 0}  # nothing unsanitized reached a tier
    for f in pipe["findings"]:
        assert f["auto_apply_status"] == "ESCALATED"
        assert f["status"] == "ESCALATED"
        assert f["reason"].startswith("airlock_error: ")
        assert f["gate_status"] == "NOT_RUN"
        assert f["tier_used"] == "T3"
    for r in pipe["receipts"]:
        assert r["airlock_error"] == "leak-check blocked token"
        assert r["projected_fields"] == {}
        assert "swasthya-demo-citizen-kyc-pii" not in str(r)


def test_missing_opa_is_visible_not_a_pass(tf_scan, monkeypatch):
    monkeypatch.setattr(po, "find_opa_binary", lambda: None)
    pipe = po.run_local_scan_pipeline(tf_scan, region="ap-south-1")
    assert po.OPA_MISSING_WARNING in pipe["warnings"]
    statuses = {f["gate_status"] for f in pipe["findings"]}
    assert statuses <= {"SKIPPED_NO_OPA", "NOT_RUN"}
    skipped = [f for f in pipe["findings"] if f["gate_status"] == "SKIPPED_NO_OPA"]
    assert skipped, "expected at least one T0/T1 candidate that would have gone through the gate"
    for f in skipped:
        assert f["auto_apply_status"] == "NEEDS_APPROVAL"
        assert "gate skipped" in f["reason"].lower()
        assert "not verified" in f["reason"].lower()
    for f in pipe["findings"]:
        if f["gate_status"] == "NOT_RUN":
            assert f["auto_apply_status"] == "ESCALATED"


def test_gate_runs_when_opa_present(tf_scan):
    if not find_opa_binary():
        pytest.skip("OPA binary not available")
    pipe = po.run_local_scan_pipeline(tf_scan, region="ap-south-1")
    assert po.OPA_MISSING_WARNING not in pipe["warnings"]
    statuses = {f["gate_status"] for f in pipe["findings"]}
    assert statuses & {"PASSED", "REJECTED"}
    assert "SKIPPED_NO_OPA" not in statuses
    for f in pipe["findings"]:
        if f["gate_status"] == "REJECTED":
            assert f["auto_apply_status"] == "ESCALATED"
        if f["gate_status"] == "PASSED" and not f["escalated"]:
            assert f["auto_apply_status"] == "NEEDS_APPROVAL"


def test_gate_exception_fails_closed(tf_scan, monkeypatch):
    if not find_opa_binary():
        pytest.skip("OPA binary not available")

    def broken_gate(_cases):
        raise RuntimeError("opa eval crashed")

    monkeypatch.setattr(po, "gate_many", broken_gate)
    pipe = po.run_local_scan_pipeline(tf_scan, region="ap-south-1")
    gated = [f for f in pipe["findings"] if f["gate_status"] != "NOT_RUN"]
    assert gated
    for f in gated:
        assert f["gate_status"] == "REJECTED"
        assert f["auto_apply_status"] == "ESCALATED"


def test_legacy_scan_result_without_resources_still_works(tf_scan):
    legacy = {k: v for k, v in tf_scan.items() if k not in ("resources", "scan_warnings")}
    pipe = po.run_local_scan_pipeline(legacy, region="ap-south-1")
    assert pipe["inventory"] == []
    assert pipe["crown_jewel_source"] == "fallback_all_buckets"
    assert len(pipe["findings"]) == len(tf_scan["raw_findings"])
    assert all(f["source"] == "iac" for f in pipe["findings"])


def test_managed_admin_policy_path_is_reported_not_silently_uncut(plan_scan, tf_scan):
    """The Lambda role's AWS-managed AdministratorAccess path cannot be cut by the MILP
    (prioritize treats managed statements as non-actionable); the pipeline must say so."""
    out = po.run_local_scan_pipeline(plan_scan, region="ap-south-1")
    managed = out["interdiction"].get("non_actionable") or []
    assert [m["policy"] for m in managed] == ["AdministratorAccess"]
    assert managed[0]["principals"] == ["acme-reports-lambda-role"]
    assert any("AWS-managed policy AdministratorAccess" in w for w in out["warnings"])

    clean = po.run_local_scan_pipeline(tf_scan, region="ap-south-1")
    assert not clean["interdiction"].get("non_actionable")
    assert not any("AWS-managed policy" in w for w in clean["warnings"])


def test_scan_reuses_cached_ollama_probe(monkeypatch):
    """A scan must not pay the Ollama connect timeout every time; start_ollama clears the cache."""
    from local_engine import ollama_manager as om

    calls = {"n": 0}

    def probe(endpoint=om.DEFAULT_OLLAMA_URL, timeout=1.5):
        calls["n"] += 1
        return {"running": False, "error": "offline"}

    monkeypatch.setattr(om, "check_ollama_status", probe)
    om.invalidate_ollama_status_cache()
    assert om.cached_ollama_status()["running"] is False
    assert om.cached_ollama_status()["running"] is False
    assert calls["n"] == 1
    om.invalidate_ollama_status_cache()
    om.cached_ollama_status()
    assert calls["n"] == 2
    om.invalidate_ollama_status_cache()
