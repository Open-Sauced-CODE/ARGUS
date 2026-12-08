"""Audit log: hash chain, external checkpoints and the self-verifying export.

A hash chain only shows that the log is internally consistent: someone who can write the
database can rebuild the whole chain. A checkpoint (seq, hash) recorded elsewhere is what
detects that, and the export carries a standalone verifier for it.
"""

import io
import json
import sqlite3
import subprocess
import sys
import threading
import urllib.request
import zipfile
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from backend.api_server import STATE, ArgusAppHandler, get_session_token  # noqa: E402
from local_engine.hcl_writer import build_audit_bundle_zip  # noqa: E402
from local_engine.state_store import LocalStateStore, audit_entry_hash  # noqa: E402


def _store(tmp_path) -> LocalStateStore:
    store = LocalStateStore(tmp_path / "argus_state.db")
    store.append_audit("scan_completed", {"scan_id": "s1", "findings": 3})
    store.append_audit("approved", {"decision": "approve"}, finding_id="F-1", actor="local-user")
    store.append_audit("scan_completed", {"scan_id": "s2", "findings": 2})
    return store


def _rewrite_chain(db_path: Path, *, change_seq: int, new_payload: dict) -> None:
    """What an attacker with database access does: edit an entry and recompute every later hash."""
    with closing(sqlite3.connect(str(db_path))) as conn:
        rows = conn.execute(
            "SELECT seq, at, kind, finding_id, actor, payload_json FROM audit_log ORDER BY seq"
        ).fetchall()
        prev = "0" * 64
        with conn:
            for seq, at, kind, fid, actor, payload_json in rows:
                if seq == change_seq:
                    payload_json = json.dumps(new_payload, sort_keys=True)
                digest = audit_entry_hash(prev, at, kind, fid, actor, payload_json)
                conn.execute("UPDATE audit_log SET payload_json = ?, prev_hash = ?, hash = ? WHERE seq = ?",
                             (payload_json, prev, digest, seq))
                prev = digest


def test_chain_verifies_and_matches_its_own_checkpoint(tmp_path):
    store = _store(tmp_path)
    v = store.verify_audit_chain()
    assert v["ok"] and v["entries"] == 3 and v["head_seq"] == 3
    again = store.verify_audit_chain(expect_seq=v["head_seq"], expect_hash=v["head"])
    assert again["ok"] and again["checkpoint"]["matches"]


def test_rewritten_chain_is_consistent_but_fails_the_checkpoint(tmp_path):
    store = _store(tmp_path)
    checkpoint = store.verify_audit_chain()
    _rewrite_chain(store.db_path, change_seq=2, new_payload={"decision": "reject"})
    assert store.verify_audit_chain()["ok"] is True          # the chain alone cannot tell
    v = store.verify_audit_chain(expect_seq=checkpoint["head_seq"], expect_hash=checkpoint["head"])
    assert v["ok"] is False and v["checkpoint"]["matches"] is False


def test_plain_edit_breaks_the_chain(tmp_path):
    store = _store(tmp_path)
    with closing(sqlite3.connect(str(store.db_path))) as conn, conn:
        conn.execute("UPDATE audit_log SET payload_json = '{}' WHERE seq = 2")
    v = store.verify_audit_chain()
    assert v["ok"] is False and v["broken_at"] == 2


def test_truncated_log_fails_the_checkpoint(tmp_path):
    store = _store(tmp_path)
    checkpoint = store.verify_audit_chain()
    with closing(sqlite3.connect(str(store.db_path))) as conn, conn:
        conn.execute("DELETE FROM audit_log WHERE seq = 3")
    v = store.verify_audit_chain(expect_seq=checkpoint["head_seq"], expect_hash=checkpoint["head"])
    assert v["ok"] is False and v["checkpoint"]["reason"]


def test_export_contains_a_working_standalone_verifier(tmp_path):
    store = _store(tmp_path)
    rows = store.export_audit()
    blob = build_audit_bundle_zip(scan_id="s2", tenant={}, findings=[], compliance=[], receipts=[], audit_rows=rows,
                                  coverage={"overall": "complete"})
    out = tmp_path / "bundle"
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        names = set(zf.namelist())
        assert {"audit_log.jsonl", "audit_checkpoint.json", "verify_audit_chain.py", "README.txt",
                "scan_coverage.json"} <= names
        manifest = json.loads(zf.read("audit_manifest.json"))
        assert "Not a certification" in manifest["nature"] and "zero_data_egress_verified" not in manifest
        zf.extractall(out)
    cp = json.loads((out / "audit_checkpoint.json").read_text(encoding="utf-8"))
    script, log = str(out / "verify_audit_chain.py"), str(out / "audit_log.jsonl")

    def run(*extra):
        return subprocess.run([sys.executable, "-I", script, log, *extra], capture_output=True, text=True).returncode

    assert run() == 0
    assert run("--seq", str(cp["head_seq"]), "--hash", cp["head_hash"]) == 0
    assert run("--seq", str(cp["head_seq"]), "--hash", "f" * 64) == 1
    lines = Path(log).read_text(encoding="utf-8").splitlines()
    tampered = json.loads(lines[1])
    tampered["payload_json"] = "{}"
    lines[1] = json.dumps(tampered)
    Path(log).write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert run() == 1


@pytest.fixture()
def local_api(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGUS_RUNTIME_MODE", "local_agent")
    monkeypatch.setenv("ARGUS_DATA_DIR", str(tmp_path / "local_data"))
    old_store = STATE.store
    STATE.store = LocalStateStore(tmp_path / "local_data" / "argus_state.db")
    STATE.reset()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), ArgusAppHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()
    STATE.store = old_store
    monkeypatch.undo()  # reset in the caller's mode, not local_agent, so later modules see their own state
    STATE.reset()


def _get(url: str):
    req = urllib.request.Request(url, headers={"X-Argus-Token": get_session_token()})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


def test_checkpoint_and_verify_endpoints(local_api):
    STATE.audit_append("approved", {"decision": "approve"}, finding_id="F-9", actor="local-user")
    code, body = _get(f"{local_api}/api/audit-log/checkpoint")
    assert code == 200
    cp = json.loads(body)
    assert cp["chain_ok"] and cp["head_seq"] >= 1 and len(cp["head_hash"]) == 64

    code, body = _get(f"{local_api}/api/audit-log/verify?seq={cp['head_seq']}&hash={cp['head_hash']}")
    assert code == 200 and json.loads(body)["checkpoint"]["matches"] is True
    code, body = _get(f"{local_api}/api/audit-log/verify?seq={cp['head_seq']}&hash={'0' * 64}")
    assert code == 200 and json.loads(body)["ok"] is False
    assert _get(f"{local_api}/api/audit-log/verify?seq=x")[0] == 400
    assert _get(f"{local_api}/api/audit-log/verify?seq=1&hash=NOTHEX")[0] == 400

    # Exporting records itself in the log, with the head it exported.
    code, blob = _get(f"{local_api}/api/audit/export")
    assert code == 200
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        rows = [json.loads(line) for line in zf.read("audit_log.jsonl").decode("utf-8").splitlines() if line]
    assert rows and rows[-1]["kind"] == "audit_export"
    assert json.loads(rows[-1]["payload_json"])["head_seq"] == cp["head_seq"]


def _post(url: str, data: dict):
    req = urllib.request.Request(url, data=json.dumps(data).encode("utf-8"), method="POST",
                                 headers={"X-Argus-Token": get_session_token(), "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


def test_api_edge_cases(local_api):
    # Unknown API paths answer with a JSON 404, not the dashboard page.
    code, body = _get(f"{local_api}/api/no-such-route")
    assert code == 404 and json.loads(body)["code"] == "NOT_FOUND"
    # A checkpoint is a (seq, hash) pair: half of one is a client error, not a failed verification.
    assert _get(f"{local_api}/api/audit-log/verify?seq=1")[0] == 400
    assert _get(f"{local_api}/api/audit-log/verify?hash={'0' * 64}")[0] == 400
    # The agent only talks to an Ollama endpoint on this machine.
    code, body = _post(f"{local_api}/api/local/ollama/start", {"endpoint": "http://169.254.169.254/latest"})
    assert code == 400 and "this machine" in json.loads(body)["error"]


def test_checkpoint_endpoints_require_the_session_token(local_api):
    for path in ("/api/audit-log/checkpoint", "/api/audit-log/verify?seq=1&hash=" + "0" * 64):
        try:
            urllib.request.urlopen(f"{local_api}{path}", timeout=10)
            raise AssertionError(f"{path} answered without a token")
        except urllib.error.HTTPError as err:
            assert err.code in (401, 403), path
