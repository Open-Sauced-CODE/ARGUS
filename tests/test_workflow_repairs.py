"""Regression coverage for the bounded local model and source repair gates."""

import subprocess
from pathlib import Path

import pytest

from local_engine import agent_llm
from local_engine.paths import find_opa_binary
from local_engine.scanners.terraform_scanner import scan_terraform_directory
from local_engine.workflow_repairs import OPERATIONS, render_and_check, validate_input


def test_local_agent_uses_only_enumerated_tools_and_outcomes(monkeypatch):
    replies = iter([{"action": "inspect"}, {"action": "fix"}])
    monkeypatch.setattr(agent_llm, "_chat", lambda *_: next(replies))
    calls, trace = [], []
    result = agent_llm.consult(
        model="qwen3.5:4b", objective="Inspect the test operation.",
        context={"rule": "test"}, inspections={"inspect": lambda: calls.append("inspect") or {"count": 1}},
        decisions=("fix", "abstain"), trace=lambda *entry: trace.append(entry),
    )
    assert result == "fix"
    assert calls == ["inspect"]
    assert [entry[:2] for entry in trace] == [(1, "in_progress"), (1, "completed"), (2, "in_progress"), (2, "completed")]
    monkeypatch.setattr(agent_llm, "_chat", lambda *_: {"action": "fix", "extra": "unexpected"})
    with pytest.raises(ValueError, match="unsupported action"):
        agent_llm.consult(model="qwen3.5:4b", objective="Test", context={}, inspections={},
                          decisions=("fix",), trace=lambda *_: None)


def test_model_selection_respects_offline_policy(monkeypatch):
    status = {"running": True, "models": ["qwen3.5:4b", "gemma4:e2b"]}
    monkeypatch.delenv("ARGUS_WORKFLOW_REASONER", raising=False)
    monkeypatch.setenv("ARGUS_OLLAMA_ENABLED", "1")
    assert agent_llm.reasoning_model(status) == "qwen3.5:4b"
    assert agent_llm.reasoning_model({"running": True, "models": ["gemma4:e2b"]}) is None
    monkeypatch.setenv("ARGUS_WORKFLOW_REASONER", "gemma4:e2b")
    assert agent_llm.reasoning_model(status) == "gemma4:e2b"
    monkeypatch.setenv("ARGUS_OLLAMA_ENABLED", "0")
    assert agent_llm.reasoning_model(status) is None


@pytest.mark.parametrize(("operation", "value"), [
    ("restrict_ingress", "0.0.0.0/0"),
    ("remove_full_admin_statement", ""),
    ("enable_bucket_logging", "module.foreign.aws_s3_bucket.logs"),
    ("enable_database_encryption", ""),
])
def test_missing_or_unsafe_owner_input_holds_operation(operation, value):
    with pytest.raises(ValueError):
        validate_input(operation, value)


def test_encryption_uses_pinned_source_and_independent_opa_scan(tmp_path):
    if not find_opa_binary():
        pytest.skip("OPA is required for the source verification contract")
    repo = tmp_path / "repo"
    repo.mkdir()
    source = repo / "storage.tf"
    source.write_text('resource "aws_s3_bucket" "example" {\n  bucket = "synthetic-test-repair"\n}\n', encoding="utf-8")
    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()
    git("init", "-q")
    git("add", "storage.tf")
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "fixture")
    revision = git("rev-parse", "HEAD")
    finding = next(f for f in scan_terraform_directory(repo)["raw_findings"]
                   if f["rule_id"] == "cis.s3_default_encryption")
    source.write_text("# unrelated dirty checkout\n", encoding="utf-8")
    result = render_and_check(
        finding, {"repo_root": str(repo), "base_sha": revision, "tracked": True, "rel_path": "storage.tf"},
        OPERATIONS[finding["rule_id"]], "",
    )
    assert all(result["checks"].values()), result["checks"]
    assert result["tracked_files"] == ["storage.tf"]
    assert '"AES256"' in result["raw_diff"]
    assert source.read_text(encoding="utf-8") == "# unrelated dirty checkout\n"
