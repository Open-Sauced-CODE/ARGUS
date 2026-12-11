"""Browser end-to-end checks for the dashboard against a real ARGUS server (Playwright).

Opt in with ARGUS_E2E=1 (needs `pip install playwright`, a browser, and `dashboard/dist` built):

    ARGUS_E2E=1 pytest tests/e2e -q                         # bundled Chromium
    ARGUS_E2E=1 ARGUS_E2E_CHANNEL=msedge pytest tests/e2e   # installed Edge (Windows)

Each test starts its own server on a random port with a throwaway data directory, so it never
touches an ARGUS agent already running on 127.0.0.1:8742. No AWS, Ollama or GPU is used.
"""

import json
import os
import re
import sys
import threading
import urllib.request
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

pytestmark = pytest.mark.skipif(os.environ.get("ARGUS_E2E") != "1", reason="browser E2E: set ARGUS_E2E=1")

DIST_INDEX = REPO_ROOT / "dashboard" / "dist" / "index.html"
FIXTURE_TF = REPO_ROOT / "testbeds" / "sample_dpdp_infra"
# Strings that exist only in the bundled fictional sample.
SAMPLE_MARKERS = ("SwasthyaPay", "developer-raynor", "bastion-sg", "app-deployer-role")
LOCAL_PAGES = ["/", "/map", "/plan", "/compliance", "/approvals", "/proof", "/inventory"]


@pytest.fixture(scope="module")
def browser():
    if not DIST_INDEX.is_file():
        pytest.fail("dashboard/dist is missing: run the dashboard build first (npx vite build)")
    sync_api = pytest.importorskip("playwright.sync_api")
    channel = os.environ.get("ARGUS_E2E_CHANNEL") or None
    with sync_api.sync_playwright() as pw:
        b = pw.chromium.launch(channel=channel, headless=True)
        yield b
        b.close()


@contextmanager
def argus_server(mode: str, tmp_path: Path, monkeypatch):
    import backend.api_server as srv_mod
    from backend.api_server import STATE, ArgusAppHandler
    from local_engine import pipeline_orchestrator
    from local_engine.state_store import LocalStateStore

    monkeypatch.setenv("ARGUS_RUNTIME_MODE", mode)
    monkeypatch.setenv("ARGUS_DATA_DIR", str(tmp_path / f"data-{mode}"))
    # Hermetic: no local model, whatever is running on this machine.
    offline = {"running": False, "models": [], "argus_sft_ready": False, "argus_rft_ready": False}
    monkeypatch.setattr(pipeline_orchestrator, "cached_ollama_status", lambda *a, **k: dict(offline))
    if hasattr(srv_mod, "check_ollama_status"):
        monkeypatch.setattr(srv_mod, "check_ollama_status", lambda *a, **k: dict(offline))
    old_store = STATE.store
    STATE.store = LocalStateStore(tmp_path / f"data-{mode}" / "argus_state.db") if mode == "local_agent" else None
    STATE.reset()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), ArgusAppHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    handle = {"url": f"http://127.0.0.1:{srv.server_address[1]}", "server": srv, "stopped": False}
    try:
        yield handle
    finally:
        if not handle["stopped"]:
            srv.shutdown()
        srv.server_close()
        STATE.store = old_store
        monkeypatch.undo()  # reset in the caller's mode, not the one this server ran in
        STATE.reset()


def _stop(handle) -> None:
    handle["server"].shutdown()
    handle["server"].server_close()
    handle["stopped"] = True


def _api(base: str, path: str, data=None):
    from backend.api_server import get_session_token

    req = urllib.request.Request(f"{base}{path}", method="POST" if data is not None else "GET",
                                 headers={"X-Argus-Token": get_session_token(), "Content-Type": "application/json"})
    body = json.dumps(data).encode("utf-8") if data is not None else None
    with urllib.request.urlopen(req, data=body, timeout=180) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _dismiss_overlays(page) -> None:
    """Close the first-run tour or connect dialog if one opened over the page."""
    for _ in range(3):
        dialog = page.locator("[role=dialog]")
        if dialog.count() == 0 or not dialog.first.is_visible():
            return
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)
        close = page.get_by_role("button", name=re.compile(r"^(close|skip|dismiss|not now)", re.I))
        if close.count() and close.first.is_visible():
            close.first.click()


def _assert_no_sample(page, where: str) -> None:
    text = page.locator("body").inner_text()
    for marker in SAMPLE_MARKERS:
        assert marker not in text, f"sample data ({marker}) shown on {where}"


def _goto(page, url: str) -> None:
    page.goto(url, wait_until="networkidle")
    _dismiss_overlays(page)


def test_local_start_shows_no_demo_data(browser, tmp_path, monkeypatch):
    with argus_server("local_agent", tmp_path, monkeypatch) as agent:
        page = browser.new_page()
        _goto(page, f"{agent['url']}/")
        page.get_by_text("No scan yet").first.wait_for(timeout=15000)
        for path in LOCAL_PAGES:
            _goto(page, f"{agent['url']}{path}")
            _assert_no_sample(page, path)
        page.close()


def test_agent_disconnect_shows_error_not_sample(browser, tmp_path, monkeypatch):
    with argus_server("local_agent", tmp_path, monkeypatch) as agent:
        page = browser.new_page()
        _goto(page, f"{agent['url']}/compliance")
        _assert_no_sample(page, "/compliance before disconnect")
        _stop(agent)
        # Client-side navigation: the SPA stays loaded and refetches from the stopped agent.
        page.get_by_role("link", name=re.compile("overview", re.I)).first.click()
        page.locator("[role=alert]").first.wait_for(timeout=15000)
        _assert_no_sample(page, "overview after disconnect")
        page.close()


def test_showcase_then_local_switch_drops_sample_data(browser, tmp_path, monkeypatch):
    with argus_server("cloud_showcase", tmp_path, monkeypatch) as showcase:
        page = browser.new_page()
        _goto(page, f"{showcase['url']}/")
        assert "SwasthyaPay" in page.locator("body").inner_text(), "showcase should keep its fictional sample"
    with argus_server("local_agent", tmp_path, monkeypatch) as agent:
        # What "Use local engine" does on the portal: open the agent's own page in this tab.
        _goto(page, f"{agent['url']}/")
        for path in LOCAL_PAGES:
            _goto(page, f"{agent['url']}{path}")
            _assert_no_sample(page, f"{path} after switching from the showcase")
        # In-page toggle away from and back to the local engine must not bring sample data in either.
        badge = page.get_by_role("button", name=re.compile("local engine", re.I))
        if badge.count():
            badge.first.click()
            _assert_no_sample(page, "after toggling to the showcase view on the agent page")
            use_local = page.get_by_role("button", name=re.compile("use local engine", re.I))
            if use_local.count():
                use_local.first.click()
            _assert_no_sample(page, "after toggling back to the local engine")
        page.close()


def test_approval_keeps_the_finding_open(browser, tmp_path, monkeypatch):
    with argus_server("local_agent", tmp_path, monkeypatch) as agent:
        result = _api(agent["url"], "/api/scan/terraform", {"directory": str(FIXTURE_TF), "region": "ap-south-1"})
        assert result.get("findings_count", 0) > 0 or _api(agent["url"], "/api/findings"), result
        pending = _api(agent["url"], "/api/approvals")
        target = next((f for f in pending if f.get("auto_apply_status") == "NEEDS_APPROVAL"), None)
        if target is None:
            pytest.skip("the fixture produced no finding awaiting approval")
        fid = target["finding_id"]

        page = browser.new_page()
        _goto(page, f"{agent['url']}/approvals?finding={fid}")
        page.get_by_role("button", name=re.compile("approve fix", re.I)).first.click()
        page.get_by_text("Approved, awaiting verification").first.wait_for(timeout=15000)

        finding = next(f for f in _api(agent["url"], "/api/findings") if f["finding_id"] == fid)
        assert finding.get("remediation_status") != "VERIFIED"
        assert (finding.get("lifecycle") or {}).get("state") != "closed"
        rule = next(r for r in _api(agent["url"], "/api/compliance") if fid in (r.get("finding_ids") or []))
        assert rule["approved_open_count"] >= 1 and rule["failing_count"] >= 1  # still counted as open

        _goto(page, f"{agent['url']}/compliance")
        _assert_no_sample(page, "/compliance after approval")
        page.close()


def test_import_classification_in_asset_review(browser, tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from backend.api_server import STATE
    with argus_server("local_agent", tmp_path, monkeypatch) as agent:
        resource = "arn:aws:s3:::fixture-records"
        STATE.apply_scan_payload({"scan_id":"s3-fixture", "source_type":"aws", "account_ids":["111122223333"],
            "regions":["us-east-1"], "target":"fixture", "inventory":[{"source":"live", "type":"aws_s3_bucket",
            "resource_id":resource, "account_id":"111122223333", "region":"us-east-1", "name":"fixture-records",
            "details":{"creation_time":"2026-01-01", "effective_exposure":"unknown"}}]}, scan_key="fixture")
        page = browser.new_page()
        _goto(page, f"{agent['url']}/asset-review")
        page.get_by_text(resource, exact=True).wait_for()
        now = datetime.now(timezone.utc)
        row = {"account_id":"111122223333", "region":"us-east-1", "resource_id":resource,
               "source":"owner_catalog", "record_id":"catalog-1", "revision":1, "value":"personal",
               "inspection_scope":"owner_attestation", "observed_at":(now-timedelta(hours=1)).isoformat(),
               "expires_at":(now+timedelta(days=1)).isoformat(), "retain_until":(now+timedelta(days=2)).isoformat()}
        page.get_by_label("Import metadata JSON").set_input_files(
            {"name":"evidence.json", "mimeType":"application/json", "buffer":json.dumps([row]).encode()})
        page.get_by_text("Imported 1 observations.", exact=False).wait_for()
        page.reload()
        page.get_by_text(resource, exact=True).click()
        page.get_by_text("Classification · personal", exact=False).wait_for()
        page.close()


def test_workflows_showcase_is_clearly_simulated(browser, tmp_path, monkeypatch):
    with argus_server("cloud_showcase", tmp_path, monkeypatch) as showcase:
        page = browser.new_page()
        _goto(page, f"{showcase['url']}/workflows")
        page.get_by_text("Simulated preview", exact=False).first.wait_for(timeout=15000)
        page.get_by_text("wfr-showcase-payroll-001", exact=False).first.wait_for(timeout=15000)
        assert page.get_by_role("button", name=re.compile("open github draft pr", re.I)).count() == 0
        page.close()


def test_multi_agent_workflow_browser_journey(browser, tmp_path, monkeypatch):
    import shutil
    import subprocess

    git_bin = shutil.which("git")
    if not git_bin:
        pytest.skip("git is required for workflow E2E test")

    repo = tmp_path / "e2e_client_repo"
    (repo / ".argus").mkdir(parents=True)
    (repo / "envs" / "staging").mkdir(parents=True)
    (repo / ".argus" / "ownership.json").write_text(
        json.dumps(
            {
                "buckets": {
                    "e2e-payroll-staging": {
                        "accountable_owner": "maya.patel@northstar-payroll.example",
                        "environment": "staging",
                        "intended_access": "private",
                        "approved_readers": ["e2e-reporter-role"],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    (repo / "envs" / "staging" / "storage.tf").write_text(
        '''
resource "aws_s3_bucket" "payroll" {
  bucket = "e2e-payroll-staging"
  tags = {
    DataClassification = "personal"
    Environment        = "staging"
  }
}

resource "aws_s3_bucket_public_access_block" "payroll" {
  bucket                  = aws_s3_bucket.payroll.id
  block_public_acls       = false
  block_public_policy     = false
  ignore_public_acls      = false
  restrict_public_buckets = false
}

resource "aws_iam_role" "reporter" {
  name = "e2e-reporter-role"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "ecs-tasks.amazonaws.com" } }]
  })
}

resource "aws_iam_policy" "reporter_read" {
  name = "e2e-reporter-read"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["s3:GetObject"]
      Resource = "arn:aws:s3:::e2e-payroll-staging/*"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "attach" {
  role       = aws_iam_role.reporter.name
  policy_arn = aws_iam_policy.reporter_read.arn
}
''',
        encoding="utf-8",
    )
    subprocess.run([git_bin, "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run([git_bin, "-C", str(repo), "config", "user.name", "E2E User"], check=True, capture_output=True)
    subprocess.run([git_bin, "-C", str(repo), "config", "user.email", "e2e@example.com"], check=True, capture_output=True)
    subprocess.run([git_bin, "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run([git_bin, "-C", str(repo), "commit", "-m", "Initial E2E repo"], check=True, capture_output=True)

    with argus_server("local_agent", tmp_path, monkeypatch) as agent:
        scan = _api(agent["url"], "/api/scan/terraform", {"directory": str(repo), "region": "ap-south-1"})
        assert scan.get("findings_count", 0) > 0
        findings = _api(agent["url"], "/api/findings")
        target = next(f for f in findings if f["rule_id"] == "cis.s3_public_access_block")

        page = browser.new_page()
        _goto(page, f"{agent['url']}/approvals?finding={target['finding_id']}")
        page.get_by_role("link", name=re.compile("run agent workflow", re.I)).click()
        page.wait_for_url(re.compile(r"/workflows\?finding="), timeout=15000)

        page.get_by_role("button", name=re.compile("run workflow", re.I)).click()
        page.get_by_text("Agent orchestration & thinking trace", exact=False).wait_for(timeout=15000)
        page.get_by_text("1a. Investigation worker", exact=False).wait_for(timeout=15000)
        page.get_by_text("1b. Source & ownership worker", exact=False).wait_for(timeout=15000)
        page.get_by_text("e2e-reporter-role", exact=False).first.wait_for(timeout=15000)
        page.get_by_role("button", name=re.compile("record owner decision", re.I)).wait_for(timeout=15000)

        page.get_by_role("button", name=re.compile("record owner decision", re.I)).click()
        page.get_by_text("3. Candidate repair, independent obligations & exact diff", exact=False).wait_for(timeout=20000)
        page.get_by_text("Diff SHA-256:", exact=False).wait_for(timeout=15000)
        page.get_by_role("button", name=re.compile("approve frozen diff", re.I)).wait_for(timeout=15000)

        # Open in Graph preserves pinned revision banner
        page.get_by_role("link", name=re.compile("open in graph", re.I)).click()
        page.wait_for_url(re.compile(r"/map\?.*pinned_rev="), timeout=15000)
        page.get_by_text("Showing modeled graph relationships for workflow pinned revision", exact=False).wait_for(timeout=15000)
        page.get_by_role("link", name=re.compile("back to workflows", re.I)).click()
        page.wait_for_url(re.compile(r"/workflows"), timeout=15000)

        # Approve frozen diff and create local branch
        page.get_by_role("button", name=re.compile("approve frozen diff", re.I)).click()
        page.get_by_role("button", name=re.compile("create local branch", re.I)).click()
        page.get_by_text("argus/wf-", exact=False).first.wait_for(timeout=15000)

        # Refresh reconstructs persisted state from backend API
        page.reload(wait_until="networkidle")
        _dismiss_overlays(page)
        page.get_by_text("Workflow runs (1)", exact=False).wait_for(timeout=15000)
        page.get_by_text("Diff SHA-256:", exact=False).wait_for(timeout=15000)
        _assert_no_sample(page, "/workflows after refresh")
        page.close()
