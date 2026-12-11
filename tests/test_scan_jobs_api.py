"""Scan lifecycle API: async jobs, progress, history, re-scan carry-over, node marks,
inventory, doctor, scanner role and remediation actions (local_agent mode).

Scanner / pipeline / remediation functions are replaced by fakes that follow the shared
contract shapes, so these tests do not depend on the engine's internals. One test runs the
real Terraform pipeline on testbeds/sample_dpdp_infra through the async job path.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import pytest
import yaml

import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import backend.api_server as srv_mod
from backend.api_server import (
    SCAN_JOBS,
    STATE,
    ArgusAppHandler,
    IamGuardBlockedError,
    _call_with_supported_kwargs,
    get_session_token,
)
from local_engine.coverage import COMPLETE, GLOBAL, UNREADABLE, CoverageRecorder
from local_engine.state_store import LocalStateStore
from privacy.iam_guard import FORBIDDEN_ACTIONS


# -----------------------------------------------------------------------------
# helpers
# -----------------------------------------------------------------------------

def _request(url: str, method: str = "GET", data: Optional[dict] = None, *, with_token: bool = True):
    req = urllib.request.Request(url, method=method)
    req.add_header("Content-Type", "application/json")
    if with_token:
        req.add_header("X-Argus-Token", get_session_token())
    body = json.dumps(data).encode("utf-8") if data is not None else None
    try:
        with urllib.request.urlopen(req, data=body, timeout=60) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw.decode("utf-8")) if raw else None)
    except urllib.error.HTTPError as err:
        raw = err.read()
        return err.code, (json.loads(raw.decode("utf-8")) if raw else None)


def _approve(base, fid):
    code, findings = _request(f"{base}/api/findings")
    assert code == 200
    reviewed = next(f for f in findings if f["finding_id"] == fid)
    return _request(f"{base}/api/approvals/{fid}/approve", "POST", {"review_digest": reviewed["review_digest"]})


def _poll(base: str, scan_id: str, *, until=lambda st: st["state"] != "running", timeout: float = 120.0) -> Dict[str, Any]:
    deadline = time.time() + timeout
    last: Dict[str, Any] = {}
    while time.time() < deadline:
        code, last = _request(f"{base}/api/scan/{scan_id}/status")
        assert code == 200, last
        if until(last):
            return last
        time.sleep(0.05)
    raise AssertionError(f"scan {scan_id} did not reach the expected state: {last}")


def _finding(fid: str, rule: str, name: str, addr: Optional[str] = None, *, source_file: Optional[str] = None,
             status: str = "NEEDS_APPROVAL", source: str = "iac") -> Dict[str, Any]:
    return {
        "finding_id": fid,
        "rule_id": rule,
        "rule_title": rule,
        "title": f"Remediate {rule} on {name}",
        "resource_id": "RESOURCE_1",
        "resource_name": name,
        "resource_address": addr,
        "resource_type": "aws_s3_bucket",
        "severity": "HIGH",
        "status": "NEEDS_REVIEW" if status == "NEEDS_APPROVAL" else status,
        "auto_apply_status": status,
        "m2_confidence": None,
        "confidence": "n/a",
        "certified": False,
        "reason": "Autonomy OFF",
        "escalated": status == "ESCALATED",
        "tier_used": "T0",
        "source": source,
        "account_id": None,
        "region": "ap-south-1",
        "source_file": source_file,
        "gate_status": "PASSED",
        "remediation_status": None,
        "patch_ir": {"finding_id": fid, "resource_ref": "RESOURCE_1", "ops": [], "rationale_ref": rule},
        "diff": {"before": "", "after": ""},
    }


class FakeEngine:
    """Contract-shaped fakes for the scanners and run_local_scan_pipeline."""

    def __init__(self):
        self.findings: List[Dict[str, Any]] = []
        self.inventory: List[Dict[str, Any]] = []
        self.pipeline_calls: List[Dict[str, Any]] = []
        self.aws_calls: List[Dict[str, Any]] = []
        self.block_at: Optional[str] = None
        self.release = threading.Event()
        self.reached = threading.Event()
        self.scan_error: Optional[BaseException] = None
        # Coverage the fake scanner reports. "complete": every file / collector read in full.
        # "omit": no coverage at all (an older scanner). A dict: reported as-is.
        self.coverage: Any = "complete"
        self.unreadable_files: List[str] = []
        self.unreadable_collectors: List[str] = []

    def _coverage(self, source_type: str, target: str, regions: Optional[List[str]] = None) -> Optional[Dict[str, Any]]:
        if isinstance(self.coverage, dict):
            return json.loads(json.dumps(self.coverage))
        if self.coverage == "omit":
            return None
        if source_type == "aws":
            cov = CoverageRecorder("aws")
            for acct in ("111122223333", "222233334444"):
                cov.account(acct)
                for col in ("s3", "iam", "account_summary"):
                    state = UNREADABLE if col in self.unreadable_collectors else COMPLETE
                    cov.collector(acct, GLOBAL, col, state, "AccessDenied" if state == UNREADABLE else None)
                for rgn in regions or ["ap-south-1"]:
                    for col in ("ec2_security_groups", "ec2_instances", "rds", "lambda", "cloudtrail", "guardduty"):
                        state = UNREADABLE if col in self.unreadable_collectors else COMPLETE
                        cov.collector(acct, rgn, col, state, "AccessDenied" if state == UNREADABLE else None)
            cov.regions(regions or ["ap-south-1"])
            return cov.to_dict()
        cov = CoverageRecorder(source_type, root=target if source_type == "terraform" else str(Path(target).parent))
        if source_type == "terraform":
            for name in ("main.tf",):
                bad = name in self.unreadable_files
                cov.file(f"{target}/{name}", UNREADABLE if bad else COMPLETE, "parse error" if bad else None)
        else:
            cov.file(target, COMPLETE)
        return cov.to_dict()

    def _scan_result(self, source_type: str, target: str, regions: Optional[List[str]] = None) -> Dict[str, Any]:
        out = {
            "source_type": source_type,
            "target": target,
            "files_scanned": [f"{target}/main.tf"] if source_type == "terraform" else [],
            "opa_used": False,
            "session": None,
            "raw_findings": [{"finding_id": f["finding_id"], "rule_id": f["rule_id"]} for f in self.findings],
            "resources": [],
            "scan_warnings": ["scanner warning"],
        }
        cov = self._coverage(source_type, target, regions)
        if cov is not None:
            out["coverage"] = cov
        return out

    def scan_terraform_directory(self, directory, approved_regions=None):
        if self.scan_error is not None:
            raise self.scan_error
        if not Path(directory).exists():
            raise FileNotFoundError(f"Directory not found: {directory}")
        return self._scan_result("terraform", str(directory))

    def scan_terraform_plan(self, plan, approved_regions=None):
        res = self._scan_result("tfplan", "plan.json" if isinstance(plan, dict) else str(plan))
        res["files_scanned"] = []
        return res

    def scan_aws_account(self, profile=None, role_arn=None, external_id=None, region="ap-south-1", *,
                         regions=None, targets=None, on_progress=None):
        self.aws_calls.append(
            {"profile": profile, "role_arn": role_arn, "external_id": external_id, "region": region,
             "regions": regions, "targets": targets, "on_progress": on_progress}
        )
        if self.scan_error is not None:
            raise self.scan_error
        if on_progress:
            on_progress("auth_check", 0.2, {"accounts": 2})
            on_progress("enumerate", 0.8, {"resources": 7, "regions": len(regions or [region])})
        res = self._scan_result("aws", "aws", list(regions or [region]))
        res.update(
            {
                "account_id": "111122223333",
                "account_ids": ["111122223333", "222233334444"],
                "regions": list(regions or [region]),
                "identity": "arn:aws:iam::111122223333:user/argus",
                "watchlist_warnings": ["s3:ListBucket"],
            }
        )
        return res

    def pipeline(self, scan_result, *, region="ap-south-1", marks=None, on_progress=None):
        self.pipeline_calls.append({"marks": marks, "region": region, "source_type": scan_result.get("source_type")})
        findings = json.loads(json.dumps(self.findings))
        for stage, p in (("graph", 0.1), ("risk", 0.3), ("plan", 0.5), ("remediate", 0.7), ("gate", 0.9), ("done", 1.0)):
            if on_progress:
                on_progress(stage, p, {"nodes": 3, "edges": 2, "findings": len(findings)})
            if self.block_at == stage:
                self.reached.set()
                assert self.release.wait(30), "test never released the fake pipeline"
        rule_ids = sorted({f["rule_id"] for f in findings})
        compliance = [
            {
                "rule_id": rid,
                "name": rid,
                "score_pct": 0,
                "failing_count": 99,  # deliberately stale: STATE must recompute
                "violations_count": 99,
                "review_count": 0,
                "status": "FAIL",
                "is_visibility_flag": False,
                "category": "test",
                "description": "test",
                "finding_ids": [f["finding_id"] for f in findings if f["rule_id"] == rid],
            }
            for rid in rule_ids
        ]
        return {
            "scan_id": "scan-from-pipeline",
            "scanned_time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "source_type": scan_result.get("source_type", "terraform"),
            "target": scan_result.get("target", ""),
            "account_id": scan_result.get("account_id"),
            "identity": scan_result.get("identity"),
            "opa_used": False,
            "m2_status": {"certified": False, "status": "PENDING_CALIBRATION"},
            "ollama_status": {"running": False},
            "findings": findings,
            "compliance": compliance,
            "interdiction": {
                "budget": 3, "baseline_likelihood": 0.5, "residual_likelihood": 0.2, "selected_findings": [],
                "edges_interdicted": [], "cost_spent": 0, "attacker_shortest_path_cost": 0.0,
                "baseline_path_cost": 0.0, "selected_fixes": [], "pareto_curve": [],
            },
            "graph": {
                "nodes": [
                    {"id": "arn:aws:s3:::records", "label": "records", "kind": "bucket", "isCrownJewel": False, "isEntry": False, "details": {}},
                    {"id": "arn:aws:iam::111122223333:role/app", "label": "app", "kind": "role", "isCrownJewel": False, "isEntry": False, "details": {}},
                    {"id": "sg-1", "label": "sg", "kind": "sg", "isCrownJewel": False, "isEntry": True, "details": {}},
                ],
                "edges": [{"source": "sg-1", "target": "arn:aws:iam::111122223333:role/app"},
                          {"source": "arn:aws:iam::111122223333:role/app", "target": "arn:aws:s3:::records"}],
            },
            "receipts": [],
            "warnings": ["scanner warning", "OPA missing: verification gate skipped"],
            "inventory": json.loads(json.dumps(self.inventory)),
            "account_ids": scan_result.get("account_ids") or [],
            "regions": scan_result.get("regions") or [region],
            "crown_jewel_source": "fallback_all_buckets",
            "coverage": scan_result.get("coverage"),
        }


@pytest.fixture()
def local_server(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGUS_RUNTIME_MODE", "local_agent")
    monkeypatch.setenv("ARGUS_DATA_DIR", str(tmp_path / "local_data"))
    old_store = STATE.store
    SCAN_JOBS.clear()
    STATE.store = LocalStateStore(tmp_path / "local_data" / "argus_state.db")
    STATE.last_iam_guard = None
    STATE._mem_marks = {}
    STATE._mem_scan_params = None
    STATE.reset()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), ArgusAppHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{port}", tmp_path
    for sid in SCAN_JOBS.active_ids():
        SCAN_JOBS.wait(sid, 60)
    srv.shutdown()
    srv.server_close()
    SCAN_JOBS.clear()
    STATE.store = old_store
    STATE.last_iam_guard = None
    STATE.reset()


@pytest.fixture()
def fake_engine(monkeypatch):
    eng = FakeEngine()
    monkeypatch.setattr(srv_mod, "scan_terraform_directory", eng.scan_terraform_directory)
    monkeypatch.setattr(srv_mod, "scan_terraform_plan", eng.scan_terraform_plan)
    monkeypatch.setattr(srv_mod, "scan_aws_account", eng.scan_aws_account)
    monkeypatch.setattr(srv_mod, "run_local_scan_pipeline", eng.pipeline)
    yield eng
    eng.release.set()


# -----------------------------------------------------------------------------
# 1. Real pipeline through the async job path
# -----------------------------------------------------------------------------

def test_async_terraform_scan_runs_real_pipeline_on_sample_infra(local_server):
    base, _ = local_server
    sample = REPO_ROOT / "testbeds" / "sample_dpdp_infra"
    code, started = _request(
        f"{base}/api/scan/terraform", "POST", {"directory": str(sample), "region": "ap-south-1", "async": True}
    )
    assert code == 202, started
    assert started["state"] == "running" and started["scan_id"]
    sid = started["scan_id"]

    st = _poll(base, sid, timeout=300)
    assert st["state"] == "done", st
    assert st["stage"] == "done" and st["progress"] == 1.0
    assert st["error"] is None
    assert st["source_type"] == "terraform"
    assert st["started_at"] and st["finished_at"]
    res = st["result"]
    assert res["success"] is True and res["scan_id"] == sid
    assert res["findings_count"] >= 5
    assert st["counts"]["findings"] == res["findings_count"]
    assert st["counts"]["nodes"] == res["nodes_count"] > 0
    assert set(st["counts"]) == {"accounts", "regions", "resources", "nodes", "edges", "findings"}

    code, scans = _request(f"{base}/api/scans")
    assert code == 200 and scans["active"] == []
    row = next(r for r in scans["scans"] if r["scan_id"] == sid)
    assert row["state"] == "done" and row["findings_count"] == res["findings_count"]

    code, ov = _request(f"{base}/api/overview")
    assert ov["data_source"] == "live_scan"
    assert ov["last_scan"]["scan_id"] == sid and ov["last_scan"]["source_type"] == "terraform"
    assert ov["verified_count"] == 0
    code, status = _request(f"{base}/api/local/status")
    assert status["data_source"] == "live_scan" and status["last_scan"]["scan_id"] == sid

    code, findings = _request(f"{base}/api/findings")
    assert len(findings) == res["findings_count"]
    assert all("remediation_status" in f for f in findings)

    code, inv = _request(f"{base}/api/inventory")
    assert code == 200 and len(inv["rows"]) > 0
    assert sum(inv["summary"]["by_type"].values()) == len(inv["rows"])
    assert inv["last_scan"]["scan_id"] == sid


def test_local_workspace_is_empty_before_any_scan(local_server):
    """The local agent never shows sample findings: before the first scan every view is empty."""
    base, _ = local_server
    code, ov = _request(f"{base}/api/overview")
    assert code == 200 and ov["data_source"] == "none" and ov["last_scan"] is None
    assert ov["headline"] == "No scan yet."
    assert ov["waiting_findings"] == [] and ov["compliance"] == [] and ov["pending_approvals_count"] == 0
    assert ov["graph_summary"] == {"total_nodes": 0, "total_edges": 0}
    assert "SwasthyaPay" not in json.dumps(ov)
    for path in ("/api/findings", "/api/compliance"):
        code, body = _request(f"{base}{path}")
        assert code == 200 and body == [], path
    code, graph = _request(f"{base}/api/graph")
    assert code == 200 and graph["nodes"] == [] and graph["edges"] == []
    code, inv = _request(f"{base}/api/inventory")
    assert inv["rows"] == [] and inv["last_scan"] is None and inv["warnings"] == [] and inv["coverage"] is None
    assert inv["summary"] == {"by_type": {}, "by_account": {}, "by_region": {}, "by_source": {}}
    code, redacted = _request(f"{base}/api/local/status", with_token=False)
    assert redacted["data_source"] == "none" and "last_scan" not in redacted


# -----------------------------------------------------------------------------
# 2. Progress, single-scan limit, failures
# -----------------------------------------------------------------------------

def test_async_scan_reports_pipeline_stage_and_blocks_a_second_scan(local_server, fake_engine):
    base, tmp_path = local_server
    fake_engine.findings = [_finding("F-1", "dpdp.rule6_public_exposure", "records", "aws_s3_bucket.records")]
    fake_engine.block_at = "remediate"

    code, started = _request(f"{base}/api/scan/terraform", "POST", {"directory": str(tmp_path), "async": True})
    assert code == 202
    sid = started["scan_id"]
    assert fake_engine.reached.wait(30)
    st = _poll(base, sid, until=lambda s: s["stage"] == "remediate")
    assert st["state"] == "running"
    assert 0.4 < st["progress"] < 1.0
    assert st["counts"]["nodes"] == 3 and st["counts"]["findings"] == 1

    # Only one scan at a time, async or not.
    code, busy = _request(f"{base}/api/scan/aws", "POST", {"profile": "dev", "async": True})
    assert code == 409 and busy["active_scan_id"] == sid and busy["code"] == "SCAN_IN_PROGRESS"
    code, busy = _request(f"{base}/api/scan/terraform", "POST", {"directory": str(tmp_path)})
    assert code == 409 and busy["active_scan_id"] == sid
    code, scans = _request(f"{base}/api/scans")
    assert scans["active"] == [sid]

    fake_engine.release.set()
    st = _poll(base, sid)
    assert st["state"] == "done" and st["progress"] == 1.0
    assert "OPA missing: verification gate skipped" in st["warnings"]
    assert "scanner warning" in st["warnings"]
    assert st["warnings"].count("scanner warning") == 1
    assert STATE.scan_id == sid  # the job id is the workspace scan id


def test_failed_jobs_report_errors_iam_guard_and_history(local_server, fake_engine):
    base, tmp_path = local_server
    fake_engine.scan_error = IamGuardBlockedError(
        "Scan blocked by privacy.iam_guard", forbidden=["s3:GetObject", "kms:Decrypt"], identity="arn:aws:iam::1:user/admin"
    )
    code, started = _request(f"{base}/api/scan/aws", "POST", {"profile": "admin", "async": True})
    assert code == 202
    st = _poll(base, started["scan_id"])
    assert st["state"] == "failed"
    assert st["error_code"] == "IAM_GUARD_BLOCKED"
    assert st["forbidden_permissions"] == ["s3:GetObject", "kms:Decrypt"]
    assert "iam_guard" in st["error"]
    assert st["result"] is None

    # Sync path keeps the historical 403 response.
    code, body = _request(f"{base}/api/scan/aws", "POST", {"profile": "admin"})
    assert code == 403 and body["code"] == "IAM_GUARD_BLOCKED" and "s3:GetObject" in body["forbidden_permissions"]

    code, doctor = _request(f"{base}/api/local/doctor")
    aws_check = next(c for c in doctor["checks"] if c["id"] == "aws_identity")
    assert aws_check["state"] == "error" and "s3:GetObject" in aws_check["detail"]

    fake_engine.scan_error = RuntimeError("disk on fire")
    code, started = _request(f"{base}/api/scan/terraform", "POST", {"directory": str(tmp_path), "async": True})
    st = _poll(base, started["scan_id"])
    assert st["state"] == "failed" and st["error"] == "disk on fire" and st["error_code"] == "SCAN_FAILED"

    code, scans = _request(f"{base}/api/scans")
    failed = [r for r in scans["scans"] if r["state"] == "failed"]
    assert len(failed) >= 3 and all(r["error"] for r in failed)
    # A failed scan never replaces the workspace (still empty: no sample data in local mode).
    code, ov = _request(f"{base}/api/overview")
    assert ov["data_source"] == "none" and ov["last_scan"] is None


def test_scan_request_validation_and_unknown_status(local_server, fake_engine):
    base, tmp_path = local_server
    code, body = _request(f"{base}/api/scan/terraform", "POST", {"async": True})
    assert code == 400 and "directory" in body["error"]
    code, body = _request(f"{base}/api/scan/tfplan", "POST", {"async": True})
    assert code == 400 and "planPath" in body["error"]
    code, body = _request(f"{base}/api/scan/aws", "POST", {"targets": [{"label": "no creds"}], "async": True})
    assert code == 400
    code, body = _request(f"{base}/api/scan/github", "POST", {"repoUrl": "file:///c:/x", "async": True})
    assert code == 400 and "https://" in body["error"]
    code, body = _request(f"{base}/api/scan/scan-does-not-exist/status")
    assert code == 404
    code, body = _request(f"{base}/api/scan/rescan", "POST", {})
    assert code == 400 and body["code"] == "NO_PREVIOUS_SCAN"

    # A missing directory fails the job with a clear error.
    code, started = _request(f"{base}/api/scan/terraform", "POST", {"directory": str(tmp_path / "nope"), "async": True})
    st = _poll(base, started["scan_id"])
    assert st["state"] == "failed" and st["error_code"] == "INVALID_INPUT"


def test_tfplan_scan_with_inline_plan_json(local_server, fake_engine):
    base, _ = local_server
    fake_engine.findings = [_finding("F-p1", "dpdp.rule6a", "kyc", "aws_s3_bucket.kyc")]
    code, started = _request(
        f"{base}/api/scan/tfplan", "POST", {"planJson": {"format_version": "1.2", "resource_changes": []}, "async": True}
    )
    assert code == 202
    st = _poll(base, started["scan_id"])
    assert st["state"] == "done" and st["source_type"] == "tfplan"
    assert st["result"]["source_type"] == "tfplan" and st["result"]["findings_count"] == 1
    code, ov = _request(f"{base}/api/overview")
    assert ov["last_scan"]["source_type"] == "tfplan"


def test_aws_scan_passes_regions_and_targets_per_contract(local_server, fake_engine):
    base, _ = local_server
    fake_engine.findings = [_finding("F-a1", "dpdp.rule6_public_exposure", "records", None, source="live")]
    body = {
        "profile": "dev",
        "regions": ["ap-south-1", "ap-south-2"],
        "targets": [{"roleArn": "arn:aws:iam::222233334444:role/ArgusScannerRole", "externalId": "e" * 20, "label": "prod"}],
        "async": True,
    }
    code, started = _request(f"{base}/api/scan/aws", "POST", body)
    assert code == 202
    st = _poll(base, started["scan_id"])
    assert st["state"] == "done", st
    call = fake_engine.aws_calls[-1]
    assert call["regions"] == ["ap-south-1", "ap-south-2"]
    assert call["targets"] == [
        {"profile": "dev", "label": "primary"},
        {"role_arn": "arn:aws:iam::222233334444:role/ArgusScannerRole", "external_id": "e" * 20, "label": "prod"},
    ]
    assert callable(call["on_progress"])
    assert st["counts"]["accounts"] == 2 and st["counts"]["regions"] == 2
    assert "s3:ListBucket granted (watchlist)" in st["warnings"]
    assert st["result"]["account_ids"] == ["111122223333", "222233334444"]
    assert st["result"]["watchlist_warnings"] == ["s3:ListBucket"]

    code, doctor = _request(f"{base}/api/local/doctor")
    aws_check = next(c for c in doctor["checks"] if c["id"] == "aws_identity")
    assert aws_check["state"] == "warn" and "s3:ListBucket" in aws_check["detail"]

    # Rescan repeats the same request.
    code, res = _request(f"{base}/api/scan/rescan", "POST", {})
    assert code == 200 and res["success"] is True
    assert fake_engine.aws_calls[-1]["targets"] == call["targets"]


def test_call_with_supported_kwargs_drops_unknown_options():
    def old_pipeline(scan_result, *, region="ap-south-1"):
        return (scan_result, region)

    out, dropped = _call_with_supported_kwargs(old_pipeline, {"x": 1}, region="eu-west-1", marks={}, on_progress=None)
    assert out == ({"x": 1}, "eu-west-1") and sorted(dropped) == ["marks", "on_progress"]


# -----------------------------------------------------------------------------
# 3. Re-scan carry-over, VERIFIED and compliance recomputation
# -----------------------------------------------------------------------------

def test_rescan_carries_over_decisions_and_verifies_fixed_findings(local_server, fake_engine, monkeypatch):
    base, tmp_path = local_server
    rule = "dpdp.rule6_public_exposure"
    tf_file = str(tmp_path / "main.tf")
    fake_engine.findings = [
        _finding("F-A", rule, "a", "aws_s3_bucket.a", source_file=tf_file),
        _finding("F-B", rule, "b", "aws_s3_bucket.b", source_file=tf_file),
        _finding("F-C", "dpdp.rule6a", "c", "aws_s3_bucket.c", source_file=tf_file),
        _finding("F-E", rule, "e", "aws_s3_bucket.e", source_file=tf_file),
    ]
    exported: List[str] = []

    def fake_export(finding, exports_dir=None):
        exported.append(finding["finding_id"])
        return {"ok": True, "patch_path": str(tmp_path / f"{finding['finding_id']}.patch"),
                "content": "--- a/main.tf\n+++ b/main.tf\n@@ -1 +1 @@\n-x\n+y\n", "applies_cleanly": True, "error": None}

    def fake_pr(finding, *, base_branch=None, push=True, create_pr=True):
        return {"ok": True, "branch": f"argus/fix-{finding['finding_id']}", "commit": "abc123", "pushed": push,
                "pr_url": None, "compare_url": "https://github.com/o/r/compare/main...argus/fix", "message": "Branch pushed", "error": None}

    monkeypatch.setattr(srv_mod, "export_patch_file", fake_export)
    monkeypatch.setattr(srv_mod, "open_pull_request", fake_pr)

    code, first = _request(f"{base}/api/scan/terraform", "POST", {"directory": str(tmp_path)})
    assert code == 200 and first["findings_count"] == 4
    code, comp = _request(f"{base}/api/compliance")
    r6 = next(r for r in comp if r["rule_id"] == rule)
    assert r6["failing_count"] == 3  # recomputed, not the pipeline's stale 99
    score_before = {r["rule_id"]: r["score_pct"] for r in comp}
    code, ov = _request(f"{base}/api/overview")
    dpdp_before = ov["compliance"]

    code, res = _approve(base, "F-A")
    assert code == 200
    # Approval is a reviewer decision, not a fix: the finding stays open and says so.
    assert res["finding"]["auto_apply_status"] == "APPROVED"
    assert res["finding"]["lifecycle"]["state"] == "open"
    assert res["finding"]["lifecycle"]["label"] == "Approved, awaiting verification"
    assert res["finding"]["lifecycle"]["verification"]["rescan"] == "pending"
    assert "awaiting verification" in res["message"] and "re-scan" in res["message"]
    code, res = _request(f"{base}/api/approvals/F-B/export-patch", "POST", {})
    assert code == 200 and res["success"] is True and res["applies_cleanly"] is True
    assert res["finding"]["remediation_status"] == "PATCH_EXPORTED" and exported == ["F-B"]
    assert res["finding"]["lifecycle"]["state"] == "open"
    assert res["finding"]["lifecycle"]["verification"]["patch"] == "validated"
    assert res["content"].startswith("--- a/main.tf")
    code, res = _request(f"{base}/api/approvals/F-C/open-pr", "POST", {"push": False})
    assert code == 200 and res["success"] is True and res["pushed"] is False
    assert res["branch"] == "argus/fix-F-C" and res["compare_url"]
    # push=False: only a local branch exists, so the finding must not claim a pull request.
    assert res["finding"]["remediation_status"] == "BRANCH_CREATED"
    assert res["finding"]["lifecycle"]["label"] == "Fix branch created, awaiting verification"

    # Approving, exporting a patch and opening a PR change nothing in compliance.
    code, comp = _request(f"{base}/api/compliance")
    r6 = next(r for r in comp if r["rule_id"] == rule)
    assert r6["failing_count"] == 3 and r6["approved_open_count"] == 1
    assert {r["rule_id"]: r["score_pct"] for r in comp} == score_before
    code, ov = _request(f"{base}/api/overview")
    assert [(r["rule_id"], r["score_pct"], r["failing_count"]) for r in ov["compliance"]] == [
        (r["rule_id"], r["score_pct"], r["failing_count"]) for r in dpdp_before
    ]
    code, findings = _request(f"{base}/api/findings")
    assert len(findings) == 4 and all(f["lifecycle"]["state"] == "open" for f in findings)

    # Saved state reloads with the same open counts (no "approved == resolved" on load).
    reloaded = srv_mod.StateManager(persist_store=LocalStateStore(tmp_path / "local_data" / "argus_state.db"))
    reloaded.recalculate()
    assert next(r for r in reloaded.compliance if r["rule_id"] == rule)["failing_count"] == 3

    # Second scan: B was fixed in the code; new finding ids (matching is by rule + resource).
    fake_engine.findings = [
        _finding("F-A2", rule, "a", "aws_s3_bucket.a", source_file=tf_file),
        _finding("F-C2", "dpdp.rule6a", "c", "aws_s3_bucket.c", source_file=tf_file),
        _finding("F-E2", rule, "e", "aws_s3_bucket.e", source_file=tf_file),
        _finding("F-D2", rule, "d", "aws_s3_bucket.d", source_file=tf_file),
    ]
    code, second = _request(f"{base}/api/scan/rescan", "POST", {})
    assert code == 200, second
    assert second["rescan"] is True and second["rescan_of"] == first["scan_id"]
    assert second["carried_over"] == 2 and second["newly_verified"] == 1 and second["verified_count"] == 1

    code, findings = _request(f"{base}/api/findings")
    by_id = {f["finding_id"]: f for f in findings}
    assert by_id["F-A2"]["auto_apply_status"] == "APPROVED"
    # Still reported by the re-scan, so still open even though it was approved.
    assert by_id["F-A2"]["lifecycle"]["state"] == "open"
    assert by_id["F-A2"]["lifecycle"]["label"] == "Approved, awaiting verification"
    assert by_id["F-C2"]["remediation_status"] == "BRANCH_CREATED"
    assert by_id["F-C2"]["auto_apply_status"] == "NEEDS_APPROVAL"
    assert by_id["F-E2"]["remediation_status"] is None and by_id["F-D2"]["remediation_status"] is None

    code, both = _request(f"{base}/api/findings?include_verified=1")
    assert [f["finding_id"] for f in both["findings"]] == ["F-A2", "F-C2", "F-E2", "F-D2"]
    assert [v["finding_id"] for v in both["verified_findings"]] == ["F-B"]
    assert both["verified_findings"][0]["remediation_status"] == "VERIFIED"
    assert both["verified_findings"][0]["previous_remediation_status"] == "PATCH_EXPORTED"
    assert "main.tf" in both["verified_findings"][0]["verification_evidence"]
    assert both["verified_findings"][0]["lifecycle"]["state"] == "closed"
    assert both["verified_findings"][0]["lifecycle"]["verification"]["rescan"] == "confirmed"
    code, ov = _request(f"{base}/api/overview")
    assert ov["verified_count"] == 1
    code, comp = _request(f"{base}/api/compliance")
    r6 = next(r for r in comp if r["rule_id"] == rule)
    assert r6["failing_count"] == 3 and r6["status"] == "FAIL"  # A2 (approved, still open) + E2 + D2
    assert r6["verified_count"] == 1

    # Third scan (async): A fixed too, B regressed.
    fake_engine.findings = [
        _finding("F-B3", rule, "b", "aws_s3_bucket.b", source_file=tf_file),
        _finding("F-C3", "dpdp.rule6a", "c", "aws_s3_bucket.c", source_file=tf_file),
    ]
    code, started = _request(f"{base}/api/scan/rescan", "POST", {"async": True})
    assert code == 202
    st = _poll(base, started["scan_id"])
    assert st["state"] == "done" and st["result"]["rescan"] is True
    code, both = _request(f"{base}/api/findings?include_verified=true")
    assert [v["finding_id"] for v in both["verified_findings"]] == ["F-A2"]
    assert next(f for f in both["findings"] if f["finding_id"] == "F-B3")["remediation_status"] is None

    code, scans = _request(f"{base}/api/scans")
    assert scans["scans"][0]["rescan_of"] == second["scan_id"]


def test_new_scan_of_a_different_source_clears_verified(local_server, fake_engine, tmp_path):
    base, tmp = local_server
    other = tmp / "other"
    other.mkdir()
    fake_engine.findings = [_finding("F-1", "dpdp.rule6a", "x", "aws_s3_bucket.x", source_file=str(tmp / "main.tf"))]
    _request(f"{base}/api/scan/terraform", "POST", {"directory": str(tmp)})
    _approve(base, "F-1")
    fake_engine.findings = []
    code, res = _request(f"{base}/api/scan/terraform", "POST", {"directory": str(tmp)})  # same source => re-scan
    assert res["rescan"] is True and res["verified_count"] == 1
    code, res = _request(f"{base}/api/scan/terraform", "POST", {"directory": str(other)})
    assert res["rescan"] is False and res["verified_count"] == 0


def _approve_then_rescan(base: str, tmp_path: Path, fake_engine: FakeEngine, **coverage_setup) -> Dict[str, Any]:
    tf_file = str(tmp_path / "main.tf")
    fake_engine.findings = [_finding("F-1", "dpdp.rule6a", "x", "aws_s3_bucket.x", source_file=tf_file)]
    code, _ = _request(f"{base}/api/scan/terraform", "POST", {"directory": str(tmp_path)})
    assert code == 200
    code, _ = _approve(base, "F-1")
    assert code == 200
    fake_engine.findings = []  # the re-scan no longer reports it ...
    for k, v in coverage_setup.items():
        setattr(fake_engine, k, v)
    code, res = _request(f"{base}/api/scan/rescan", "POST", {})
    assert code == 200, res
    return res


def test_rescan_that_could_not_parse_the_file_keeps_the_finding_open(local_server, fake_engine):
    """... but main.tf could not be parsed, so absence is not evidence of a fix."""
    base, tmp_path = local_server
    res = _approve_then_rescan(base, tmp_path, fake_engine, unreadable_files=["main.tf"])
    assert res["newly_verified"] == 0 and res["verified_count"] == 0 and res["not_rechecked"] == 1
    code, findings = _request(f"{base}/api/findings")
    assert [f["finding_id"] for f in findings] == ["F-1"]
    f = findings[0]
    assert f["coverage_state"] == "not_rechecked" and "could not be parsed" in f["coverage_reason"]
    assert f["auto_apply_status"] == "APPROVED"  # the decision is kept
    assert f["lifecycle"] == {
        "state": "open",
        "label": "Open (last re-scan could not check it)",
        "verification": {"gate": "passed", "patch": "not_exported", "rescan": "not_rechecked"},
    }
    code, comp = _request(f"{base}/api/compliance")
    r = next(r for r in comp if r["rule_id"] == "dpdp.rule6a")
    assert r["failing_count"] == 1 and r["not_rechecked_count"] == 1 and r["status"] != "PASS"
    code, inv = _request(f"{base}/api/inventory")
    assert inv["coverage"]["overall"] == "unreadable" and inv["coverage_summary"]["files_unreadable"] == 1


def test_rescan_without_coverage_never_verifies(local_server, fake_engine):
    base, tmp_path = local_server
    res = _approve_then_rescan(base, tmp_path, fake_engine, coverage="omit")
    assert res["verified_count"] == 0 and res["not_rechecked"] == 1
    code, findings = _request(f"{base}/api/findings")
    assert findings[0]["finding_id"] == "F-1" and "did not report what it covered" in findings[0]["coverage_reason"]


def test_not_rechecked_finding_is_verified_once_a_covered_rescan_reads_it(local_server, fake_engine):
    base, tmp_path = local_server
    _approve_then_rescan(base, tmp_path, fake_engine, unreadable_files=["main.tf"])
    fake_engine.unreadable_files = []
    code, res = _request(f"{base}/api/scan/rescan", "POST", {})
    assert code == 200 and res["newly_verified"] == 1 and res["verified_count"] == 1 and res["not_rechecked"] == 0
    code, findings = _request(f"{base}/api/findings")
    assert findings == []
    code, both = _request(f"{base}/api/findings?include_verified=1")
    assert [v["finding_id"] for v in both["verified_findings"]] == ["F-1"]
    assert both["verified_findings"][0]["previous_remediation_status"] is None  # approved only
    assert "coverage_state" not in both["verified_findings"][0]


def test_unreviewed_finding_that_disappears_is_closed_without_a_verified_record(local_server, fake_engine):
    base, tmp_path = local_server
    tf_file = str(tmp_path / "main.tf")
    fake_engine.findings = [_finding("F-1", "dpdp.rule6a", "x", "aws_s3_bucket.x", source_file=tf_file)]
    _request(f"{base}/api/scan/terraform", "POST", {"directory": str(tmp_path)})
    fake_engine.findings = []
    code, res = _request(f"{base}/api/scan/rescan", "POST", {})
    assert res["verified_count"] == 0 and res["not_rechecked"] == 0
    code, findings = _request(f"{base}/api/findings")
    assert findings == []


def test_aws_rescan_with_unreadable_s3_keeps_live_finding_open(local_server, fake_engine):
    base, _ = local_server
    live = _finding("F-s3", "dpdp.rule6_public_exposure", "records", None, source="live")
    live["source_file"] = "aws://111122223333/ap-south-1/s3/records"
    live["resource_id"] = "arn:aws:s3:::records"
    live["account_id"] = "111122223333"
    fake_engine.findings = [live]
    code, _ = _request(f"{base}/api/scan/aws", "POST", {"profile": "dev"})
    assert code == 200
    _approve(base, "F-s3")

    fake_engine.findings = []
    fake_engine.unreadable_collectors = ["s3"]
    code, res = _request(f"{base}/api/scan/rescan", "POST", {})
    assert code == 200 and res["verified_count"] == 0 and res["not_rechecked"] == 1
    code, findings = _request(f"{base}/api/findings")
    assert findings[0]["coverage_state"] == "not_rechecked"
    assert "S3 buckets could not be read" in findings[0]["coverage_reason"]

    # A re-scan of another region only (S3 is global, so still read) confirms the fix once S3 is readable.
    fake_engine.unreadable_collectors = []
    code, res = _request(f"{base}/api/scan/rescan", "POST", {})
    assert res["newly_verified"] == 1 and res["verified_count"] == 1


def test_aws_rescan_missing_the_region_keeps_regional_finding_open(local_server, fake_engine):
    base, _ = local_server
    sg = _finding("F-sg", "dpdp.rule6_public_exposure", "web", None, source="live")
    sg.update(source_file="aws://111122223333/ap-south-2/ec2/sg-1", resource_id="sg-1", account_id="111122223333",
              region="ap-south-2", resource_type="AWSIpPermissionInbound")
    fake_engine.findings = [sg]
    code, _ = _request(f"{base}/api/scan/aws", "POST", {"profile": "dev", "regions": ["ap-south-1", "ap-south-2"]})
    assert code == 200
    _approve(base, "F-sg")
    # Same request (so a re-scan), but the scanner only managed to cover ap-south-1.
    fake_engine.findings = []
    cov = CoverageRecorder("aws")
    cov.account("111122223333")
    cov.regions(["ap-south-1"])
    cov.collector("111122223333", "ap-south-1", "ec2_security_groups", COMPLETE)
    fake_engine.coverage = cov.to_dict()
    code, res = _request(f"{base}/api/scan/rescan", "POST", {})
    assert res["verified_count"] == 0 and res["not_rechecked"] == 1
    code, findings = _request(f"{base}/api/findings")
    assert "region ap-south-2 was not part of the re-scan" in findings[0]["coverage_reason"]


# -----------------------------------------------------------------------------
# 4. Node marks
# -----------------------------------------------------------------------------

def test_node_marks_persist_and_trigger_async_rescan_with_marks(local_server, fake_engine):
    base, tmp_path = local_server
    arn = "arn:aws:s3:::records"
    enc = quote(arn, safe="")

    code, body = _request(f"{base}/api/graph/marks")
    assert code == 200 and body == {"marks": {}}

    # No scan yet: saved only.
    code, body = _request(f"{base}/api/graph/nodes/{enc}/marks", "POST", {"crown_jewel": True})
    assert code == 200 and body["rescan_scan_id"] is None
    assert body["marks"] == {arn: {"crown_jewel": True, "entry": None}}
    code, body = _request(f"{base}/api/graph/nodes/{enc}/marks", "POST", {"crown_jewel": "yes"})
    assert code == 400

    fake_engine.findings = [_finding("F-1", "dpdp.rule6a", "records", "aws_s3_bucket.records")]
    code, _ = _request(f"{base}/api/scan/terraform", "POST", {"directory": str(tmp_path)})
    assert code == 200
    assert fake_engine.pipeline_calls[-1]["marks"] == {arn: {"crown_jewel": True, "entry": None}}

    role = "arn:aws:iam::111122223333:role/app"
    code, body = _request(f"{base}/api/graph/nodes/{quote(role, safe='')}/marks", "POST", {"entry": True, "crown_jewel": False})
    assert code == 200 and body["rescan_scan_id"]
    st = _poll(base, body["rescan_scan_id"])
    assert st["state"] == "done" and st["result"]["rescan"] is True
    assert fake_engine.pipeline_calls[-1]["marks"] == {
        arn: {"crown_jewel": True, "entry": None},
        role: {"crown_jewel": False, "entry": True},
    }

    # Clearing both values removes the override; persisted in SQLite.
    code, body = _request(f"{base}/api/graph/nodes/{enc}/marks", "POST", {"crown_jewel": None, "entry": None})
    assert code == 200 and arn not in body["marks"]
    _poll(base, body["rescan_scan_id"])
    stored = LocalStateStore(tmp_path / "local_data" / "argus_state.db").get_node_marks()
    assert stored == {role: {"crown_jewel": False, "entry": True}}


# -----------------------------------------------------------------------------
# 5. Remediation actions: errors are errors
# -----------------------------------------------------------------------------

def test_export_patch_open_pr_and_cli_fix_error_paths(local_server, fake_engine, monkeypatch):
    base, tmp_path = local_server
    fake_engine.findings = [_finding("F-L", "dpdp.rule6_public_exposure", "records", None, source="live")]
    _request(f"{base}/api/scan/terraform", "POST", {"directory": str(tmp_path)})

    monkeypatch.setattr(
        srv_mod, "export_patch_file",
        lambda finding, exports_dir=None: {"ok": False, "patch_path": None, "content": "", "applies_cleanly": False,
                                           "error": "Not an IaC finding: no Terraform source file."},
    )
    monkeypatch.setattr(
        srv_mod, "open_pull_request",
        lambda finding, **kw: {"ok": False, "error": "Not inside a git repository", "message": "", "branch": None},
    )
    monkeypatch.setattr(
        srv_mod, "aws_cli_fix",
        lambda finding: {"commands": [f"aws s3api put-public-access-block --bucket {finding['resource_name']} ..."],
                         "notes": "Run with an admin profile.", "supported": True},
    )
    code, body = _request(f"{base}/api/approvals/F-L/export-patch", "POST", {})
    assert code == 400 and "IaC" in body["error"]
    code, body = _request(f"{base}/api/approvals/F-L/open-pr", "POST", {})
    assert code == 400 and body["error"] == "Not inside a git repository"
    code, findings = _request(f"{base}/api/findings")
    assert findings[0]["remediation_status"] is None  # no fake success

    code, fix = _request(f"{base}/api/approvals/F-L/cli-fix")
    assert code == 200 and fix["supported"] is True and "records" in fix["commands"][0]
    code, _ = _request(f"{base}/api/approvals/F-missing/cli-fix")
    assert code == 404
    code, _ = _request(f"{base}/api/approvals/F-missing/export-patch", "POST", {})
    assert code == 404


# -----------------------------------------------------------------------------
# 6. Inventory, doctor, scanner role
# -----------------------------------------------------------------------------

def test_inventory_summary_after_scan(local_server, fake_engine):
    base, tmp_path = local_server
    base_row = {"tags": {}, "data_class": None, "source_file": None, "address": None, "kind": None, "node_id": None,
                "is_entry": False, "is_crown_jewel": False, "findings_count": 0, "risk": None}
    fake_engine.inventory = [
        dict(base_row, resource_id="arn:aws:s3:::a", name="a", type="aws_s3_bucket", account_id="1", region="ap-south-1", source="live"),
        dict(base_row, resource_id="arn:aws:s3:::b", name="b", type="aws_s3_bucket", account_id="2", region="ap-south-1", source="live"),
        dict(base_row, resource_id="aws_iam_role.r", name="r", type="aws_iam_role", account_id=None, region=None, source="iac"),
    ]
    _request(f"{base}/api/scan/terraform", "POST", {"directory": str(tmp_path)})
    code, inv = _request(f"{base}/api/inventory")
    assert code == 200 and len(inv["rows"]) == 3
    assert inv["summary"]["by_type"] == {"aws_s3_bucket": 2, "aws_iam_role": 1}
    assert inv["summary"]["by_account"] == {"1": 1, "2": 1, "unknown": 1}
    assert inv["summary"]["by_region"] == {"ap-south-1": 2, "unknown": 1}
    assert inv["summary"]["by_source"] == {"live": 2, "iac": 1}
    assert "OPA missing: verification gate skipped" in inv["warnings"]


def test_doctor_checks_reflect_local_state(local_server, monkeypatch):
    base, _ = local_server
    code, doc = _request(f"{base}/api/local/doctor")
    assert code == 200 and doc["generated_at"]
    ids = [c["id"] for c in doc["checks"]]
    assert ids == ["engine", "opa", "ollama", "m2", "source", "aws_identity", "disk"]
    for c in doc["checks"]:
        assert c["state"] in ("ok", "warn", "error", "info") and c["label"] and c["detail"]
        if c["action"] is not None:
            assert c["action"]["kind"] in ("start_ollama", "setup_model", "scan", "open_url", "copy")
    by_id = {c["id"]: c for c in doc["checks"]}
    assert by_id["engine"]["state"] == "ok"
    assert by_id["source"]["state"] == "warn" and by_id["source"]["action"]["kind"] == "scan"
    assert by_id["m2"]["state"] in ("info", "ok")
    assert by_id["aws_identity"]["state"] == "info"
    assert "GB free" in by_id["disk"]["detail"]

    monkeypatch.setattr(srv_mod, "find_opa_binary", lambda: None)
    monkeypatch.setattr(srv_mod, "check_ollama_status", lambda: {"running": False, "ollama_installed": True})
    by_id = {c["id"]: c for c in _request(f"{base}/api/local/doctor")[1]["checks"]}
    assert by_id["opa"]["state"] == "error"
    assert by_id["ollama"]["action"]["kind"] == "start_ollama"
    monkeypatch.setattr(srv_mod, "check_ollama_status", lambda: {"running": True, "version": "0.9", "argus_sft_ready": False})
    by_id = {c["id"]: c for c in _request(f"{base}/api/local/doctor")[1]["checks"]}
    assert by_id["ollama"]["state"] == "warn" and by_id["ollama"]["action"]["kind"] == "setup_model"
    monkeypatch.setattr(srv_mod, "check_ollama_status", lambda: {"running": True, "version": "0.9", "argus_sft_ready": True})
    by_id = {c["id"]: c for c in _request(f"{base}/api/local/doctor")[1]["checks"]}
    assert by_id["ollama"]["state"] == "ok"


class _CfnLoader(yaml.SafeLoader):
    """SafeLoader that understands CloudFormation short-form tags (!Ref, !Sub, !If, ...)."""


def _cfn_tag(loader, tag_suffix, node):
    if isinstance(node, yaml.ScalarNode):
        value: Any = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node, deep=True)
    else:
        value = loader.construct_mapping(node, deep=True)
    name = "Ref" if tag_suffix == "Ref" else f"Fn::{tag_suffix}"
    return {name: value}


_CfnLoader.add_multi_constructor("!", _cfn_tag)


def _load_cfn(text: str) -> Dict[str, Any]:
    return yaml.load(text, Loader=_CfnLoader)


def _check_scanner_role(tpl: Dict[str, Any]) -> Dict[str, Any]:
    assert tpl["AWSTemplateFormatVersion"] == "2010-09-09"
    role = tpl["Resources"]["ArgusScannerRole"]
    assert role["Type"] == "AWS::IAM::Role"
    props = role["Properties"]
    assert props["RoleName"] == "ArgusScannerRole"
    assert props["MaxSessionDuration"] == 3600
    stmt = props["AssumeRolePolicyDocument"]["Statement"][0]
    assert stmt["Effect"] == "Allow" and stmt["Action"] == "sts:AssumeRole"
    assert stmt["Condition"]["StringEquals"]["sts:ExternalId"] == {"Ref": "ExternalId"}
    # Scoped trust: a named role (pattern) in the trusted account, not every principal in it.
    assert stmt["Condition"]["ArnLike"]["aws:PrincipalArn"] == {"Ref": "TrustedPrincipalArnPattern"}
    # An explicit allowlist instead of broad AWS-managed policies.
    assert "ManagedPolicyArns" not in props
    policy = next(p for p in props["Policies"] if p["PolicyName"] == "ArgusScannerReadOnly")
    statements = {st["Sid"]: st for st in policy["PolicyDocument"]["Statement"]}
    allow = statements["ArgusScannerReadMetadata"]
    assert allow["Effect"] == "Allow" and not any("*" in a for a in allow["Action"])
    assert not set(allow["Action"]) & set(FORBIDDEN_ACTIONS)
    deny = statements["DenyDataPlaneReads"]
    assert deny["Effect"] == "Deny" and deny["Resource"] == "*"
    assert set(deny["Action"]) == set(FORBIDDEN_ACTIONS)
    tags = {t["Key"]: t["Value"] for t in props["Tags"]}
    assert tags["argus:managed"] == "true"
    assert tpl["Outputs"]["RoleArn"]["Value"] == {"Fn::GetAtt": "ArgusScannerRole.Arn"}
    return stmt


def test_scanner_role_endpoint_and_templates(local_server):
    base, tmp_path = local_server
    code, role = _request(f"{base}/api/local/scanner-role")
    assert code == 200, role
    ext = role["external_id"]
    assert re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}", ext)
    assert (tmp_path / "local_data" / "external_id").read_text(encoding="utf-8").strip() == ext
    code, again = _request(f"{base}/api/local/scanner-role")
    assert again["external_id"] == ext  # stable per install

    for key in ("template_yaml", "deploy_command", "stackset_command", "role_arn_hint"):
        assert isinstance(role[key], str) and role[key]
    cmd = role["deploy_command"]
    assert cmd.startswith("aws cloudformation deploy --template-file ")
    assert "--stack-name ArgusScanner" in cmd and "--capabilities CAPABILITY_NAMED_IAM" in cmd
    assert f"--parameter-overrides ExternalId={ext} TrustedAccountId=<your-account-id>" in cmd
    assert "TrustedPrincipalArnPattern=" in cmd and "TrustedPrincipalArnPattern" in role["stackset_command"]
    assert json.loads(role["policy_json"])["Statement"][0]["Sid"] == "ArgusScannerReadMetadata"
    assert Path(role["template_path"]).read_text(encoding="utf-8") == role["template_yaml"]
    assert f"ParameterValue={ext}" in role["stackset_command"]
    assert "create-stack-instances" in role["stackset_command"]
    assert role["role_arn_hint"].endswith(":role/ArgusScannerRole")

    stmt = _check_scanner_role(_load_cfn(role["template_yaml"]))
    principal = json.dumps(stmt["Principal"])
    assert "TrustedAccountId" in principal and "AWS::AccountId" not in principal
    params = _load_cfn(role["template_yaml"])["Parameters"]
    assert {"ExternalId", "TrustedAccountId", "TrustedPrincipalArnPattern"} <= set(params)
    for name in ("TrustedAccountId", "TrustedPrincipalArnPattern"):
        assert "Default" not in params[name], name  # both must be chosen explicitly
    assert ":root" not in params["TrustedPrincipalArnPattern"]["AllowedPattern"]

    stackset = _load_cfn((REPO_ROOT / "deploy" / "aws" / "argus-scanner-stackset.yaml").read_text(encoding="utf-8"))
    _check_scanner_role(stackset)
    assert "Default" not in stackset["Parameters"]["TrustedAccountId"]
    perm_doc = (REPO_ROOT / "deploy" / "aws" / "argus-readonly-permission-set.md").read_text(encoding="utf-8")
    assert "argus-scanner-policy.json" in perm_doc
    policy_doc = (REPO_ROOT / "deploy" / "aws" / "argus-scanner-policy.json").read_text(encoding="utf-8")
    for action in FORBIDDEN_ACTIONS:
        assert f'"{action}"' in policy_doc
    assert "deploy" in (REPO_ROOT / "packaging" / "argus.spec").read_text(encoding="utf-8")


# -----------------------------------------------------------------------------
# 7. Access control
# -----------------------------------------------------------------------------

_NEW_ROUTES = [
    ("POST", "/api/scan/tfplan", {"planJson": {}}),
    ("POST", "/api/scan/rescan", {}),
    ("GET", "/api/scan/scan-x/status", None),
    ("GET", "/api/scans", None),
    ("GET", "/api/graph/marks", None),
    ("POST", "/api/graph/nodes/n1/marks", {"entry": True}),
    ("GET", "/api/inventory", None),
    ("GET", "/api/local/doctor", None),
    ("GET", "/api/local/scanner-role", None),
    ("POST", "/api/approvals/F-b42cc0f7/open-pr", {}),
    ("GET", "/api/approvals/F-b42cc0f7/cli-fix", None),
]


def test_new_routes_are_local_only_and_token_protected(local_server, monkeypatch):
    base, _ = local_server
    for method, path, body in _NEW_ROUTES:
        code, resp = _request(f"{base}{path}", method, body, with_token=False)
        assert code == 401 and resp["code"] == "TOKEN_REQUIRED", path

    monkeypatch.setenv("ARGUS_RUNTIME_MODE", "cloud_showcase")
    for method, path, body in _NEW_ROUTES + [("POST", "/api/scan/terraform", {"directory": ".", "async": True})]:
        code, resp = _request(f"{base}{path}", method, body)
        assert code == 403 and resp["code"] == "LOCAL_ENGINE_REQUIRED", path
    code, ov = _request(f"{base}/api/overview")
    assert code == 200 and ov["data_source"] == "showcase"
    code, both = _request(f"{base}/api/findings?include_verified=1")
    assert code == 200 and both["verified_findings"] == []
