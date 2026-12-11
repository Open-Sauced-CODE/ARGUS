"""The README walkthrough, step by step, against a real local agent (no model, no AWS).

If a number here changes, update the "Walkthrough" section of README.md in the same commit.
"""

import json
import shutil
import subprocess
import sys
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from backend.api_server import STATE, ArgusAppHandler, get_session_token  # noqa: E402
from local_engine import pipeline_orchestrator  # noqa: E402
from local_engine.state_store import LocalStateStore  # noqa: E402

SAMPLE = REPO_ROOT / "testbeds" / "sample_dpdp_infra"


@pytest.fixture()
def agent(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGUS_RUNTIME_MODE", "local_agent")
    monkeypatch.setenv("ARGUS_DATA_DIR", str(tmp_path / "data"))
    # The walkthrough describes the no-model case: T0 templates draft, everything else escalates.
    monkeypatch.setattr(pipeline_orchestrator, "cached_ollama_status", lambda *a, **k: {"running": False, "models": []})
    old_store = STATE.store
    STATE.store = LocalStateStore(tmp_path / "data" / "argus_state.db")
    STATE.reset()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), ArgusAppHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()
    STATE.store = old_store
    monkeypatch.undo()
    STATE.reset()


def _api(base, path, data=None):
    req = urllib.request.Request(base + path, method="POST" if data is not None else "GET",
                                 headers={"X-Argus-Token": get_session_token(), "Content-Type": "application/json"})
    body = json.dumps(data).encode("utf-8") if data is not None else None
    with urllib.request.urlopen(req, data=body, timeout=300) as resp:
        return json.loads(resp.read().decode("utf-8"))


@pytest.mark.skipif(shutil.which("git") is None, reason="git is needed to apply the exported patch")
def test_readme_walkthrough(agent, tmp_path):
    infra = tmp_path / "infra"
    shutil.copytree(SAMPLE, infra)

    # Step 1: a fresh agent has no data.
    assert _api(agent, "/api/findings") == []

    # Step 2: scan the copy of the sample Terraform.
    scan = _api(agent, "/api/scan/terraform", {"directory": str(infra), "region": "ap-south-1"})
    assert scan["findings_count"] == 12
    findings = _api(agent, "/api/findings")
    drafted = [f for f in findings if f.get("tier_used") == "T0" and f.get("gate_status") == "PASSED"]
    escalated = [f for f in findings if f.get("auto_apply_status") == "ESCALATED"]
    assert len(drafted) == 7 and len(escalated) == 5
    compliance = {r["rule_id"]: r["status"] for r in _api(agent, "/api/compliance")}
    assert compliance["dpdp.rule15_residency"] == "PASS"
    assert {compliance["dpdp.rule6_encryption"], compliance["dpdp.rule7_logging"]} == {"FAIL"}

    # Step 3: approve the default-encryption fix. It stays open.
    enc = next(f for f in findings if f["rule_id"] == "cis.s3_default_encryption")
    msg = _api(agent, f"/api/approvals/{enc['finding_id']}/approve", {"review_digest": enc["review_digest"]})["message"]
    assert "approved, awaiting verification" in msg
    rule6 = next(r for r in _api(agent, "/api/compliance") if r["rule_id"] == "dpdp.rule6_encryption")
    assert rule6["status"] == "FAIL" and rule6["approved_open_count"] == 1

    # Step 4: export the patch and apply it with git.
    exp = _api(agent, f"/api/approvals/{enc['finding_id']}/export-patch", {})
    assert exp["success"] and exp["applies_cleanly"]
    assert exp["finding"]["lifecycle"]["state"] == "open"
    subprocess.run(["git", "apply", exp["patch_path"]], cwd=infra, check=True)

    # Step 5: re-scan. The fix is confirmed; nothing else is.
    rescan = _api(agent, "/api/scan/rescan", {})
    assert rescan["findings_count"] == 10 and rescan["newly_verified"] == 1
    payload = _api(agent, "/api/findings?include_verified=1")
    verified = [f for f in payload["verified_findings"] if f["rule_id"] == "cis.s3_default_encryption"]
    assert verified and verified[0]["remediation_status"] == "VERIFIED"
    open_rules = {f["rule_id"] for f in payload["findings"]}
    assert "cis.s3_default_encryption" not in open_rules and "dpdp.rule6a" not in open_rules

    # Step 6: the audit log verifies.
    assert _api(agent, "/api/audit-log/checkpoint")["chain_ok"] is True
