"""Phase 7 step 9: the backend endpoints on top of the real pipeline (local_agent mode).

    POST /api/findings/{id}/remediate      one finding through the tiered pipeline again
    GET  /api/findings                     dashboard finding objects, now with route / p_hat / threshold / receipt ids
    GET  /api/approval-queue               what waits for a person, with plain-language diff, risk delta, receipt
    GET  /api/audit-log                    hash-chained, append-only decisions (+ chain verification)
    GET  /api/trust/status                 M2 + drift breaker: autonomy ON/OFF and the uncertified banner
    GET  /api/trust-records/{id}           the TrustRecord behind a decision
    POST /api/trust/breaker/outcome|reset  a person reports an applied change / re-arms autonomy
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_scan_jobs_api import REPO_ROOT, _poll, _request, local_server  # noqa: E402,F401  (fixture re-export)

from backend.api_server import STATE  # noqa: E402

BANNER = "Autonomous Apply: Disabled (Awaiting Certification)"


@pytest.fixture()
def scanned(local_server):
    base, tmp = local_server
    code, started = _request(f"{base}/api/scan/terraform", "POST",
                             {"directory": str(REPO_ROOT / "testbeds" / "sample_dpdp_infra"), "region": "ap-south-1",
                              "async": True})
    assert code == 202, started
    st = _poll(base, started["scan_id"], timeout=300)
    assert st["state"] == "done", st
    return base, tmp, st


def test_findings_carry_the_phase7_decision_fields(scanned):
    base, _tmp, _st = scanned
    code, findings = _request(f"{base}/api/findings")
    assert code == 200 and findings
    for f in findings:
        assert f["route"] in ("auto_applied", "queued", "escalated")
        for key in ("m2_confidence", "threshold_used", "top_contributors", "decision", "trust_record_id",
                    "privacy_receipt_id", "gate_status", "plain_diff", "autonomy"):
            assert key in f, key
        assert f["autonomy"] == "OFF"


def test_approval_queue_lists_every_pending_finding_with_diff_risk_and_receipt(scanned):
    base, _tmp, _st = scanned
    code, findings = _request(f"{base}/api/findings")
    code, q = _request(f"{base}/api/approval-queue")
    assert code == 200
    pending = {f["finding_id"] for f in findings if f["auto_apply_status"] in ("NEEDS_APPROVAL", "ESCALATED")}
    assert {i["finding_id"] for i in q["items"]} == pending and q["count"] == len(pending)
    assert q["queued"] + q["escalated"] == q["count"]
    assert q["autonomy"]["autonomy"] == "OFF" and q["autonomy"]["banner"] == BANNER
    for item in q["items"]:
        assert item["plain_diff"] and item["privacy_receipt"]["receipt_id"] == item["privacy_receipt_id"]
        assert item["queued_at"] and item["queue_status"] == "pending"
        assert "risk_delta" in item and "p_hat" in item and "threshold_used" in item


def test_audit_log_has_one_chained_decision_per_finding(scanned):
    base, tmp, st = scanned
    code, findings = _request(f"{base}/api/findings")
    code, log = _request(f"{base}/api/audit-log?limit=500")
    assert code == 200 and log["chain"]["ok"] is True
    decisions = [e for e in log["entries"] if e["kind"] == "remediation_decision"]
    assert sorted(e["finding_id"] for e in decisions) == sorted(f["finding_id"] for f in findings)
    assert all(e["payload"]["scan_id"] == st["scan_id"] for e in decisions)
    # the chain detects an edit anywhere
    db = tmp / "local_data" / "argus_state.db"
    with sqlite3.connect(str(db)) as conn:
        conn.execute("UPDATE audit_log SET payload_json = replace(payload_json, 'queued', 'auto_applied') WHERE seq = 1")
    code, log = _request(f"{base}/api/audit-log")
    assert log["chain"]["ok"] is False and log["chain"]["broken_at"] == 1


def test_trust_record_endpoint_returns_the_record_behind_a_finding(scanned):
    base, _tmp, _st = scanned
    code, findings = _request(f"{base}/api/findings")
    f = findings[0]
    code, rec = _request(f"{base}/api/trust-records/{f['trust_record_id']}")
    assert code == 200 and rec["record_id"] == f["trust_record_id"]
    assert rec["decision"]["action"] == f["decision"] and rec["context"]["finding_id"] == f["finding_id"]
    code, _ = _request(f"{base}/api/trust-records/tr-missing")
    assert code == 404


def test_remediate_endpoint_reruns_one_finding_and_logs_it(scanned):
    base, _tmp, _st = scanned
    code, findings = _request(f"{base}/api/findings")
    target = next(f for f in findings if f["route"] == "queued")
    code, res = _request(f"{base}/api/findings/{target['finding_id']}/remediate", "POST", {})
    assert code == 200, res
    assert res["success"] and res["finding"]["finding_id"] == target["finding_id"]
    assert res["outcome"]["route"] == target["route"] and res["finding"]["patch_ir"] == target["patch_ir"]
    assert res["trust_record"]["record_id"] == res["finding"]["trust_record_id"] != target["trust_record_id"]
    assert res["receipt"]["receipt_id"] == target["privacy_receipt_id"]
    code, log = _request(f"{base}/api/audit-log?finding_id={target['finding_id']}")
    assert len([e for e in log["entries"] if e["kind"] == "remediation_decision"]) == 2
    code, missing = _request(f"{base}/api/findings/F-NOPE/remediate", "POST", {})
    assert code == 404


def test_remediate_needs_the_scanner_record_from_this_session(scanned):
    base, _tmp, _st = scanned
    STATE.remediation_ctx = {}
    code, findings = _request(f"{base}/api/findings")
    code, res = _request(f"{base}/api/findings/{findings[0]['finding_id']}/remediate", "POST", {})
    assert code == 409 and "run the scan again" in res["error"]


def test_approve_closes_the_queue_item_and_is_audited(scanned):
    base, _tmp, _st = scanned
    code, q = _request(f"{base}/api/approval-queue")
    fid = next(i["finding_id"] for i in q["items"] if i["route"] == "queued")
    code, _ = _request(f"{base}/api/approvals/{fid}/approve", "POST", {})
    assert code == 200
    code, q2 = _request(f"{base}/api/approval-queue")
    assert fid not in {i["finding_id"] for i in q2["items"]}
    code, log = _request(f"{base}/api/audit-log?kind=human_approved")
    assert [e["finding_id"] for e in log["entries"]] == [fid] and log["entries"][0]["actor"] == "reviewer"
    rows = {r["finding_id"]: r for r in STATE.store.list_queue(status=None)}
    assert rows[fid]["status"] == "approved"


def test_trust_status_and_breaker_endpoints(local_server):
    base, _tmp = local_server
    code, st = _request(f"{base}/api/trust/status")
    assert code == 200 and st["autonomy"] == "OFF" and st["banner"] == BANNER
    assert st["breaker"]["state"] == "CLOSED" and st["bayes_cutoff"] == pytest.approx(0.95)
    code, r = _request(f"{base}/api/trust/breaker/outcome", "POST", {"finding_id": "F-1", "ok": False, "severe": True,
                                                                      "note": "rolled back"})
    assert code == 200 and r["breaker"]["state"] == "OPEN"
    code, r = _request(f"{base}/api/trust/breaker/reset", "POST", {"by": "security-lead"})
    assert r["breaker"]["state"] == "HALF_OPEN"
    code, bad = _request(f"{base}/api/trust/breaker/outcome", "POST", {"ok": True})
    assert code == 400
    code, log = _request(f"{base}/api/audit-log")
    assert [e["kind"] for e in log["entries"]][:2] == ["breaker_reset", "breaker_outcome"]


def test_phase7_routes_require_the_session_token(local_server):
    base, _tmp = local_server
    for path, method in (("/api/approval-queue", "GET"), ("/api/audit-log", "GET"), ("/api/trust/status", "GET"),
                         ("/api/findings/F-1/remediate", "POST"), ("/api/trust/breaker/reset", "POST")):
        code, _ = _request(f"{base}{path}", method, {} if method == "POST" else None, with_token=False)
        assert code in (401, 403), path
