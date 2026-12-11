"""Comprehensive tests for ARGUS multi-agent remediation workflow orchestration, durability, PR dispatch, and verification."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.api_server import STATE, ArgusAppHandler, get_session_token
from local_engine.github_pr import prepare_isolated_commit, push_and_open_draft_pr
from local_engine.ollama_manager import check_ollama_status
from local_engine.pipeline_orchestrator import run_local_scan_pipeline
from local_engine.scanners.terraform_scanner import scan_terraform_directory
from local_engine.state_store import LocalStateStore
from local_engine.workflow_engine import (
    APPROVED_OLLAMA_MODEL,
    WorkflowCoordinator,
)
from local_engine.workflow_retrieval import RetrievalRegistry
from local_engine.workflow_store import (
    DEFAULT_TEMPLATE_V1,
    WorkflowConflictError,
    WorkflowNotFoundError,
    WorkflowStore,
    WorkspaceAccessError,
    validate_template_definition,
)

GIT = shutil.which("git")
needs_git = pytest.mark.skipif(GIT is None, reason="git is required")


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    cp = subprocess.run(
        [GIT, "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    if check and cp.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {cp.stderr or cp.stdout}")
    return cp


def _init_git_repo(work_dir: Path, bare_dir: Path, remote_url_alias: str = "") -> str:
    """Create a bare origin repo and push initial main commit from work_dir."""
    subprocess.run([GIT, "init", "--bare", str(bare_dir)], check=True, capture_output=True, timeout=60)
    _git(work_dir, "init", "-b", "main")
    _git(work_dir, "config", "user.name", "Test Operator")
    _git(work_dir, "config", "user.email", "ops@northstar.example")
    _git(work_dir, "add", ".")
    _git(work_dir, "commit", "-m", "Initial synthetic client IaC")
    _git(work_dir, "remote", "add", "origin", str(bare_dir))
    _git(work_dir, "push", "-u", "origin", "main")
    if remote_url_alias:
        # Point pushurl to local bare repo so git push works offline while origin URL carries owner/repo
        _git(work_dir, "remote", "set-url", "origin", remote_url_alias)
        _git(work_dir, "remote", "set-url", "--push", "origin", str(bare_dir))
    return _git(work_dir, "rev-parse", "HEAD").stdout.strip()


def _create_synthetic_org_repo(root: Path) -> Path:
    """Create a realistic synthetic multi-environment Terraform repo with 4 independent cases."""
    (root / ".github").mkdir(parents=True, exist_ok=True)
    (root / ".argus").mkdir(parents=True, exist_ok=True)
    (root / "modules" / "private_data_store").mkdir(parents=True, exist_ok=True)
    (root / "modules" / "service_iam_reader").mkdir(parents=True, exist_ok=True)
    (root / "envs" / "staging").mkdir(parents=True, exist_ok=True)
    (root / "envs" / "prod").mkdir(parents=True, exist_ok=True)

    (root / ".github" / "CODEOWNERS").write_text(
        "* @northstar-platform/infra-reviewers\n/envs/staging/ @northstar-platform/payroll-code-reviewers\n",
        encoding="utf-8",
    )
    (root / ".argus" / "ownership.json").write_text(
        json.dumps(
            {
                "services": {
                    "payroll": {
                        "accountable_owner": "maya.patel@northstar-payroll.example",
                        "data_approver": "maya.patel@northstar-payroll.example",
                        "approved_readers": ["payroll-monthly-reporter"],
                    },
                    "compliance-vault": {
                        "accountable_owner": "ravi.kapoor@northstar-payroll.example",
                        "data_approver": "ravi.kapoor@northstar-payroll.example",
                        "intended_access": "private",
                    },
                },
                "buckets": {
                    "northstar-payroll-staging": {
                        "service": "payroll",
                        "environment": "staging",
                        "intended_access": "private",
                        "approved_readers": ["payroll-monthly-reporter"],
                    },
                    "northstar-public-portal-assets": {
                        "service": "docs-portal",
                        "environment": "staging",
                        "accountable_owner": "elena.ross@northstar-payroll.example",
                        "intended_access": "public",
                    },
                    "northstar-partner-settlement-staging": {
                        "service": "settlement",
                        "environment": "staging",
                        "accountable_owner": "maya.patel@northstar-payroll.example",
                        "intended_access": "private",
                        "external_dependency": "partner-clearing-444455556666",
                    },
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    (root / "modules" / "private_data_store" / "main.tf").write_text(
        '''
variable "bucket_name" { type = string }
variable "environment" { type = string }
variable "block_public_access" {
  type    = bool
  default = true
}

resource "aws_s3_bucket" "this" {
  bucket = var.bucket_name
  tags = {
    Environment        = var.environment
    DataClassification = "personal"
    IntendedAccess     = "private"
  }
}

resource "aws_s3_bucket_public_access_block" "this" {
  bucket                  = aws_s3_bucket.this.id
  block_public_acls       = var.block_public_access
  block_public_policy     = var.block_public_access
  ignore_public_acls      = var.block_public_access
  restrict_public_buckets = var.block_public_access
}

resource "aws_s3_bucket_server_side_encryption_configuration" "this" {
  bucket = aws_s3_bucket.this.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "aws:kms"
    }
  }
}

resource "aws_s3_bucket_versioning" "this" {
  bucket = aws_s3_bucket.this.id
  versioning_configuration { status = "Enabled" }
}

resource "aws_s3_bucket_logging" "this" {
  bucket        = aws_s3_bucket.this.id
  target_bucket = "northstar-central-access-logs"
  target_prefix = "s3/${var.bucket_name}/"
}

resource "aws_s3_bucket_lifecycle_configuration" "this" {
  bucket = aws_s3_bucket.this.id
  rule {
    id     = "retention"
    status = "Enabled"
    filter {}
    expiration { days = 365 }
  }
}
''',
        encoding="utf-8",
    )

    (root / "modules" / "service_iam_reader" / "main.tf").write_text(
        '''
variable "role_name" { type = string }
variable "bucket_name" { type = string }

resource "aws_iam_role" "reader" {
  name = var.role_name
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
    }]
  })
}

resource "aws_iam_policy" "read_policy" {
  name = "${var.role_name}-s3-read"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid      = "ReadNamedBucket"
      Effect   = "Allow"
      Action   = ["s3:GetObject", "s3:ListBucket"]
      Resource = [
        "arn:aws:s3:::${var.bucket_name}",
        "arn:aws:s3:::${var.bucket_name}/*"
      ]
    }]
  })
}

resource "aws_iam_role_policy_attachment" "attach" {
  role       = aws_iam_role.reader.name
  policy_arn = aws_iam_policy.read_policy.arn
}
''',
        encoding="utf-8",
    )

    # Case 1: Staging payroll bucket with incomplete PAB + named service reader
    (root / "envs" / "staging" / "payroll_storage.tf").write_text(
        '''
resource "aws_s3_bucket" "payroll_data" {
  bucket = "northstar-payroll-staging"
  tags = {
    Service            = "payroll"
    Environment        = "staging"
    DataClassification = "personal"
    IntendedAccess     = "private"
    ApprovedReader     = "payroll-monthly-reporter"
  }
}

resource "aws_s3_bucket_public_access_block" "payroll_data" {
  bucket                  = aws_s3_bucket.payroll_data.id
  block_public_acls       = false
  block_public_policy     = false
  ignore_public_acls      = false
  restrict_public_buckets = false
}

resource "aws_s3_bucket_server_side_encryption_configuration" "payroll_data" {
  bucket = aws_s3_bucket.payroll_data.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "aws:kms" }
  }
}

resource "aws_s3_bucket_versioning" "payroll_data" {
  bucket = aws_s3_bucket.payroll_data.id
  versioning_configuration { status = "Enabled" }
}

resource "aws_s3_bucket_logging" "payroll_data" {
  bucket        = aws_s3_bucket.payroll_data.id
  target_bucket = "northstar-central-access-logs"
  target_prefix = "s3/northstar-payroll-staging/"
}

resource "aws_s3_bucket_lifecycle_configuration" "payroll_data" {
  bucket = aws_s3_bucket.payroll_data.id
  rule {
    id     = "payroll-retention"
    status = "Enabled"
    filter {}
    expiration { days = 365 }
  }
}

module "payroll_reader_iam" {
  source      = "../../modules/service_iam_reader"
  role_name   = "payroll-monthly-reporter"
  bucket_name = "northstar-payroll-staging"
}
''',
        encoding="utf-8",
    )

    # Case 3a: Intended public portal bucket (abstention)
    # Case 3b: Cross-account conditional external dependency bucket (abstention)
    # Case 4a: Sibling audit archive via shared module
    (root / "envs" / "staging" / "companion_cases.tf").write_text(
        '''
resource "aws_s3_bucket" "public_portal" {
  bucket = "northstar-public-portal-assets"
  tags = {
    Service        = "docs-portal"
    Environment    = "staging"
    IntendedAccess = "public"
  }
}

resource "aws_s3_bucket" "partner_settlement" {
  bucket = "northstar-partner-settlement-staging"
  tags = {
    Service            = "settlement"
    Environment        = "staging"
    DataClassification = "personal"
    ExternalDependency = "partner-clearing-444455556666"
  }
}

resource "aws_s3_bucket_policy" "partner_settlement" {
  bucket = aws_s3_bucket.partner_settlement.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "PartnerAccountRead"
      Effect    = "Allow"
      Principal = { AWS = "arn:aws:iam::444455556666:role/clearing-ingestor" }
      Action    = ["s3:GetObject"]
      Resource  = "arn:aws:s3:::northstar-partner-settlement-staging/*"
      Condition = { StringEquals = { "aws:PrincipalOrgID" = "o-partner123" } }
    }]
  })
}

resource "aws_s3_bucket" "no_owner_bucket" {
  bucket = "northstar-unowned-scratch-staging"
  tags = {
    Environment = "staging"
  }
}

module "audit_archive_staging" {
  source              = "../../modules/private_data_store"
  bucket_name         = "northstar-audit-archive-staging"
  environment         = "staging"
  block_public_access = true
}
''',
        encoding="utf-8",
    )

    # Case 2 & Case 4b: Compliant prod store + sibling payroll_data resource label in prod
    (root / "envs" / "prod" / "payroll_storage.tf").write_text(
        '''
resource "aws_s3_bucket" "payroll_data" {
  bucket = "northstar-payroll-prod"
  tags = {
    Service            = "payroll"
    Environment        = "prod"
    DataClassification = "personal"
    IntendedAccess     = "private"
  }
}

resource "aws_s3_bucket_public_access_block" "payroll_data" {
  bucket                  = aws_s3_bucket.payroll_data.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "payroll_data" {
  bucket = aws_s3_bucket.payroll_data.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "aws:kms" }
  }
}

resource "aws_s3_bucket_versioning" "payroll_data" {
  bucket = aws_s3_bucket.payroll_data.id
  versioning_configuration { status = "Enabled" }
}

resource "aws_s3_bucket_logging" "payroll_data" {
  bucket        = aws_s3_bucket.payroll_data.id
  target_bucket = "northstar-central-access-logs"
  target_prefix = "s3/northstar-payroll-prod/"
}

resource "aws_s3_bucket_lifecycle_configuration" "payroll_data" {
  bucket = aws_s3_bucket.payroll_data.id
  rule {
    id     = "payroll-retention"
    status = "Enabled"
    filter {}
    expiration { days = 365 }
  }
}

module "compliance_vault_prod" {
  source              = "../../modules/private_data_store"
  bucket_name         = "northstar-compliance-vault-prod"
  environment         = "prod"
  block_public_access = true
}
''',
        encoding="utf-8",
    )
    return root


class _FakeGitHubState:
    def __init__(self, bare_repo: Path, fail_first_post: bool = False):
        self.bare_repo = bare_repo
        self.fail_first_post = fail_first_post
        self.post_calls = 0
        self.prs: List[Dict[str, Any]] = []


def _start_fake_github(state: _FakeGitHubState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args, **kwargs):
            return

        def _send(self, code: int, obj: Any):
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            parts = path.strip("/").split("/")
            # /repos/{owner}/{repo}/pulls
            if len(parts) == 4 and parts[0] == "repos" and parts[3] == "pulls":
                head_q = ""
                if "?" in self.path:
                    from urllib.parse import unquote

                    for kv in self.path.split("?", 1)[1].split("&"):
                        if kv.startswith("head="):
                            head_q = unquote(kv.split("=", 1)[1])
                branch = head_q.split(":", 1)[-1] if ":" in head_q else head_q
                # On the immediate post-502 reconcile check, simulate delayed visibility so branch_pushed is observed first
                if state.fail_first_post and state.post_calls == 1 and getattr(state, "reconcile_lag_once", True):
                    state.reconcile_lag_once = False
                    self._send(200, [])
                    return
                matched = [p for p in state.prs if not branch or p["head"]["ref"] == branch]
                self._send(200, matched)
                return
            # /repos/{owner}/{repo}/pulls/{num}
            if len(parts) == 5 and parts[0] == "repos" and parts[3] == "pulls":
                num = int(parts[4])
                pr = next((p for p in state.prs if p["number"] == num), None)
                if not pr:
                    self._send(404, {"message": "Not Found"})
                else:
                    self._send(200, pr)
                return
            # /repos/{owner}/{repo}/pulls/{num}/files
            if len(parts) == 6 and parts[0] == "repos" and parts[3] == "pulls" and parts[5] == "files":
                num = int(parts[4])
                pr = next((p for p in state.prs if p["number"] == num), None)
                if not pr:
                    self._send(404, {"message": "Not Found"})
                else:
                    self._send(200, [{"filename": f} for f in pr.get("_files", [])])
                return
            self._send(404, {"message": "Unknown"})

        def do_POST(self):
            ln = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(ln).decode("utf-8")) if ln else {}
            state.post_calls += 1
            parts = self.path.strip("/").split("/")
            if len(parts) == 4 and parts[0] == "repos" and parts[3] == "pulls":
                owner, repo = parts[1], parts[2]
                head_branch = body["head"]
                base_branch = body["base"]
                head_sha = _git(state.bare_repo, "rev-parse", f"refs/heads/{head_branch}").stdout.strip()
                diff_out = _git(state.bare_repo, "diff", "--name-only", f"refs/heads/{base_branch}", head_sha).stdout.splitlines()
                num = len(state.prs) + 1
                pr_obj = {
                    "number": num,
                    "html_url": f"https://github.com/{owner}/{repo}/pull/{num}",
                    "state": "open",
                    "draft": bool(body.get("draft")),
                    "title": body.get("title"),
                    "body": body.get("body"),
                    "head": {"ref": head_branch, "sha": head_sha},
                    "base": {"ref": base_branch},
                    "_files": [x.strip() for x in diff_out if x.strip()],
                }
                state.prs.append(pr_obj)
                if state.fail_first_post and state.post_calls == 1:
                    # Simulate remote accepted PR creation, but response timed out / 502!
                    self._send(502, {"message": "Simulated gateway timeout after PR creation"})
                    return
                self._send(201, pr_obj)
                return
            self._send(404, {"message": "Unknown"})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.fake_state = state  # type: ignore[attr-defined]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def _scan_to_coordinator_inputs(repo_root: Path):
    scan_res = scan_terraform_directory(repo_root, approved_regions=["ap-south-1"])
    ctx: Dict[str, Any] = {}
    pipe = run_local_scan_pipeline(scan_res, region="ap-south-1", context_out=ctx)
    raw_map = ctx.get("raw_findings") or {}
    merged = []
    for f in pipe["findings"]:
        m = dict(raw_map.get(f["finding_id"]) or {})
        m.update(f)
        if (raw_map.get(f["finding_id"]) or {}).get("attributes"):
            m["attributes"] = dict(raw_map[f["finding_id"]]["attributes"])
        merged.append(m)
    return scan_res, pipe, merged, ctx.get("graph_ctx")


def _api(base: str, path: str, method: str = "GET", payload: Any = None):
    req = urllib.request.Request(
        f"{base}{path}",
        method=method,
        headers={"X-Argus-Token": get_session_token(), "Content-Type": "application/json"},
    )
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    try:
        with urllib.request.urlopen(req, data=body, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


# -----------------------------------------------------------------------------
# Tests
# -----------------------------------------------------------------------------


def test_template_validation_and_version_pinning(tmp_path):
    ok, errs = validate_template_definition(DEFAULT_TEMPLATE_V1)
    assert ok, errs

    # Reject cycles, undeclared join inputs, and unapproved writes
    bad_cycle = {
        "nodes": [
            {"id": "a", "type": "trigger", "next": ["b"]},
            {"id": "b", "type": "specialist_task", "next": ["a"]},
        ]
    }
    ok_c, errs_c = validate_template_definition(bad_cycle)
    assert not ok_c and any("cycle" in e.lower() for e in errs_c)

    bad_write = {
        "nodes": [
            {"id": "j", "type": "parallel_join", "next": ["w"]},
            {"id": "w", "type": "approved_export", "next": []},
        ]
    }
    ok_w, errs_w = validate_template_definition(bad_write)
    assert not ok_w and len(errs_w) >= 2

    store = WorkflowStore(tmp_path / "wf.sqlite")
    run, created = store.create_run(
        workspace_id="ws-1",
        scan_id="scan-1",
        source_revision="abc123",
        finding_id="F-1",
        finding_identity=["iac", "a.tf", "b", "AWSS3Bucket", "cis.s3_public_access_block"],
        rule_id="cis.s3_public_access_block",
        resource_id="b",
        resource_address="aws_s3_bucket.b",
    )
    assert created and run["template_version"] == 1
    tpl2 = store.publish_template_version(
        "s3-pab-remediation",
        {**DEFAULT_TEMPLATE_V1, "title": "Updated v2 template"},
    )
    assert tpl2["version"] == 2
    # Existing run remains pinned to version 1
    reloaded = WorkflowStore(tmp_path / "wf.sqlite").get_run(run["run_id"], workspace_id="ws-1")
    assert reloaded["template_version"] == 1 and reloaded["template_digest"] == run["template_digest"]


@needs_git
def test_end_to_end_org_cases_draft_pr_rescan_and_negative_cases(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ARGUS_DISABLE_GIT_CREDENTIAL", "1")
    repo_dir = _create_synthetic_org_repo(tmp_path / "client_repo")
    bare_dir = tmp_path / "remote.git"
    base_sha = _init_git_repo(repo_dir, bare_dir, remote_url_alias="https://github.com/Open-Sauced-CODE/SyntheticClient.git")

    scan_res, pipe, merged, graph_ctx = _scan_to_coordinator_inputs(repo_dir)
    # Compliant prod store + audit archive must have ZERO PAB findings
    pab_names = {f["resource_name"] for f in merged if f["rule_id"] in ("cis.s3_public_access_block", "dpdp.rule6_public_exposure")}
    assert "northstar-compliance-vault-prod" not in pab_names
    assert "northstar-payroll-prod" not in pab_names
    assert "northstar-audit-archive-staging" not in pab_names
    assert "northstar-payroll-staging" in pab_names

    store = WorkflowStore(tmp_path / "data" / "state.sqlite")
    coord = WorkflowCoordinator(store)

    # Case 1: Payroll staging store with named service reader -> full Draft PR + clean-checkout re-scan
    f_payroll = next(
        f for f in merged if f["resource_name"] == "northstar-payroll-staging" and f["rule_id"] == "cis.s3_public_access_block"
    )
    run, created = coord.start_run(
        workspace_id="ws-client",
        finding=f_payroll,
        scan_id=pipe["scan_id"],
        source_revision=base_sha,
        graph=pipe["graph"],
        inventory=pipe["inventory"],
        coverage=scan_res["coverage"],
        repo_meta={"repo_root": str(repo_dir), "base_branch": "main", "commit_full": base_sha},
        execution_profile="rules_only",
        idempotency_key="start-payroll-1",
    )
    assert created and run["status"] == "awaiting_owner"
    # Parallel workers populated observations, CAN_ACCESS reader, CODEOWNERS reviewer-only, and duplicate sibling warning
    assert any(r["principal"] == "payroll-monthly-reporter" for r in run["investigation"]["reader_principals"])
    assert run["source_ownership"]["codeowners_authority"] == "code_reviewer_only"
    assert run["source_ownership"]["duplicate_candidates"]
    assert run["source_ownership"]["environment"] == "staging"

    # Restart store/coordinator from SQLite and verify durability
    coord2 = WorkflowCoordinator(WorkflowStore(tmp_path / "data" / "state.sqlite"))
    run_reloaded = coord2.store.get_run(run["run_id"], workspace_id="ws-client")
    assert run_reloaded["revision"] == run["revision"]

    # Duplicate start with same idempotency key returns same run
    run_dup, created_dup = coord2.start_run(
        workspace_id="ws-client",
        finding=f_payroll,
        scan_id=pipe["scan_id"],
        source_revision=base_sha,
        graph=pipe["graph"],
        inventory=pipe["inventory"],
        idempotency_key="start-payroll-1",
    )
    assert not created_dup and run_dup["run_id"] == run["run_id"]

    # Confirm owner intent
    run = coord2.submit_owner_decision(
        run_id=run["run_id"],
        workspace_id="ws-client",
        expected_revision=run["revision"],
        decision="confirmed",
        actor="maya.patel@northstar-payroll.example",
        intended_access="private",
        principal="payroll-monthly-reporter",
        rationale="Monthly reporting service requires read access.",
        graph_ctx=graph_ctx,
    )
    assert run["status"] == "ready_for_review", (run.get("candidate"), run.get("verification"))
    assert run["verification"]["eligible_for_pr"] is True
    obs = {o["id"]: o for o in run["obligations"]}
    assert obs["deny_public_access"]["status"] == "pass"
    assert obs["preserve_approved_read"]["status"] == "pass"
    assert obs["deployment_continuity"]["status"] == "pending"
    art = run["diff_artifact"]
    assert art["tracked_files"] == ["envs/staging/payroll_storage.tf"]

    # Viewer role cannot approve; security_reviewer can
    with pytest.raises(PermissionError):
        coord2.approve_review(
            run_id=run["run_id"],
            workspace_id="ws-client",
            expected_revision=run["revision"],
            reviewer="viewer-user",
            reviewer_role="viewer",
            diff_hash=art["diff_hash"],
            proposal_digest_val=art["proposal_digest"],
        )

    run = coord2.approve_review(
        run_id=run["run_id"],
        workspace_id="ws-client",
        expected_revision=run["revision"],
        reviewer="alex.chen@northstar-payroll.example",
        reviewer_role="security_reviewer",
        diff_hash=art["diff_hash"],
        proposal_digest_val=art["proposal_digest"],
    )
    assert run["status"] == "approved"

    # Publish via fake GitHub server that fails on 1st POST AFTER creating PR -> reconcile on retry!
    gh_state = _FakeGitHubState(bare_dir, fail_first_post=True)
    srv, api_base = _start_fake_github(gh_state)
    try:
        run_after_fail = coord2.publish_draft(
            run_id=run["run_id"],
            workspace_id="ws-client",
            expected_revision=run["revision"],
            reviewer="alex.chen@northstar-payroll.example",
            reviewer_role="security_reviewer",
            publish_mode="draft_pr",
            allowlisted_repo="Open-Sauced-CODE/SyntheticClient",
            api_base=api_base,
            token="test-token-only",
        )
        assert run_after_fail["status"] == "branch_pushed"
        assert run_after_fail["publication"]["error"]

        # Retry reconciles to original PR #1 without creating a 2nd PR!
        run = coord2.publish_draft(
            run_id=run["run_id"],
            workspace_id="ws-client",
            expected_revision=run_after_fail["revision"],
            reviewer="alex.chen@northstar-payroll.example",
            reviewer_role="security_reviewer",
            publish_mode="draft_pr",
            allowlisted_repo="Open-Sauced-CODE/SyntheticClient",
            api_base=api_base,
            token="test-token-only",
        )
        assert run["status"] == "draft_pr_opened"
        assert len(gh_state.prs) == 1
        assert run["publication"]["reconciled"] is True
        assert run["publication"]["draft"] is True
        assert run["publication"]["changed_files"] == ["envs/staging/payroll_storage.tf"]
    finally:
        srv.shutdown()
        srv.server_close()

    # Working tree of repo_dir must remain completely clean & on main
    assert _git(repo_dir, "status", "--porcelain").stdout.strip() == ""
    assert _git(repo_dir, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main"

    # Independent clean-checkout re-scan of the PR branch
    run = coord2.verify_source_commit(
        run_id=run["run_id"],
        workspace_id="ws-client",
        expected_revision=run["revision"],
        repo_source=str(bare_dir),
    )
    assert run["status"] == "source_verified"
    assert run["closure"]["source_verified"] is True
    assert run["closure"]["deployment_verified"] is False
    sv = run["closure"]["source_verification"]
    assert sv["targeted_finding_removed"] is True
    assert "northstar-compliance-vault-prod" in sv["other_buckets_findings"]
    assert sv["other_buckets_findings"]["northstar-compliance-vault-prod"] == []

    # Failed deployment provider read reopens case; simulated replay marks simulated
    run_reopen = coord2.verify_deployment(
        run_id=run["run_id"],
        workspace_id="ws-client",
        expected_revision=run["revision"],
        deployed_commit=run["publication"]["commit_sha"],
        provider_read={"block_public_acls": True, "block_public_policy": False, "ignore_public_acls": True, "restrict_public_buckets": True},
        simulated=False,
    )
    assert run_reopen["status"] == "blocked"
    assert run_reopen["closure"]["deployment_state"] == "reopened_failed_read"

    run_sim = coord2.verify_deployment(
        run_id=run["run_id"],
        workspace_id="ws-client",
        expected_revision=run_reopen["revision"],
        deployed_commit=run["publication"]["commit_sha"],
        provider_read={"block_public_acls": True, "block_public_policy": True, "ignore_public_acls": True, "restrict_public_buckets": True},
        simulated=True,
    )
    assert run_sim["status"] == "deployment_verified"
    assert run_sim["closure"]["deployment_state"] == "deployment_verified_simulated"

    # Case 3a: Intended public portal -> abstains
    f_pub = next(f for f in merged if f["resource_name"] == "northstar-public-portal-assets" and f["rule_id"] == "cis.s3_public_access_block")
    r_pub, _ = coord2.start_run(workspace_id="ws-client", finding=f_pub, scan_id=pipe["scan_id"], source_revision=base_sha, graph=pipe["graph"], inventory=pipe["inventory"])
    r_pub = coord2.submit_owner_decision(
        run_id=r_pub["run_id"], workspace_id="ws-client", expected_revision=r_pub["revision"],
        decision="confirmed", actor="elena.ross@northstar-payroll.example", intended_access="public",
    )
    assert r_pub["status"] == "escalated" and r_pub["candidate"]["abstention_kind"] == "intended_public"

    # Case 3b: Cross-account conditional policy / external dependency -> abstains with unresolved obligation
    f_ext = next(f for f in merged if f["resource_name"] == "northstar-partner-settlement-staging" and f["rule_id"] == "cis.s3_public_access_block")
    r_ext, _ = coord2.start_run(workspace_id="ws-client", finding=f_ext, scan_id=pipe["scan_id"], source_revision=base_sha, graph=pipe["graph"], inventory=pipe["inventory"])
    r_ext = coord2.submit_owner_decision(
        run_id=r_ext["run_id"], workspace_id="ws-client", expected_revision=r_ext["revision"],
        decision="confirmed", actor="maya.patel@northstar-payroll.example", intended_access="private",
    )
    assert r_ext["status"] == "escalated" and r_ext["candidate"]["abstention_kind"] == "unsupported_condition"
    assert any(o["id"] == "cross_account_effective_access" and o["status"] == "unresolved" for o in r_ext["obligations"])

    # Missing owner (CODEOWNERS only) -> blocked with missing_authority
    f_unowned = next(f for f in merged if f["resource_name"] == "northstar-unowned-scratch-staging" and f["rule_id"] == "cis.s3_public_access_block")
    r_un, _ = coord2.start_run(workspace_id="ws-client", finding=f_unowned, scan_id=pipe["scan_id"], source_revision=base_sha, graph=pipe["graph"], inventory=pipe["inventory"])
    assert r_un["source_ownership"]["authority_status"] == "missing"
    r_un = coord2.submit_owner_decision(
        run_id=r_un["run_id"], workspace_id="ws-client", expected_revision=r_un["revision"],
        decision="confirmed", actor="someone", intended_access="private",
    )
    assert r_un["status"] == "blocked" and r_un["candidate"]["abstention_kind"] == "missing_authority"


@needs_git
def test_scope_stale_revocation_lease_and_post_cancel_guards(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ARGUS_DISABLE_GIT_CREDENTIAL", "1")
    repo_dir = _create_synthetic_org_repo(tmp_path / "repo")
    bare_dir = tmp_path / "remote.git"
    base_sha = _init_git_repo(repo_dir, bare_dir, remote_url_alias="https://github.com/Open-Sauced-CODE/SyntheticClient.git")
    scan_res, pipe, merged, graph_ctx = _scan_to_coordinator_inputs(repo_dir)
    f_payroll = next(f for f in merged if f["resource_name"] == "northstar-payroll-staging" and f["rule_id"] == "cis.s3_public_access_block")

    store = WorkflowStore(tmp_path / "data" / "wf.sqlite")
    coord = WorkflowCoordinator(store)
    run, _ = coord.start_run(workspace_id="ws-1", finding=f_payroll, scan_id="s1", source_revision=base_sha, graph=pipe["graph"], inventory=pipe["inventory"])

    # Worker lease expiry rejects completion
    expired_task = store.create_task(run["run_id"], node_id="investigation", expected_run_revision=run["revision"], lease_seconds=-10)
    ok_exp, why_exp = store.complete_task(expired_task["task_id"], expected_run_revision=run["revision"], status="completed", result={"ok": True})
    assert not ok_exp and why_exp == "lease_expired"

    # Unmodeled reader in graph -> protected_read_modeled fails / unresolved and blocks PR even when another reader exists
    run_unmodeled = coord.submit_owner_decision(
        run_id=run["run_id"], workspace_id="ws-1", expected_revision=run["revision"],
        decision="confirmed", actor="maya", intended_access="private", principal="unmodeled-role",
    )
    assert run_unmodeled["status"] == "blocked"
    assert run_unmodeled["verification"]["checks"]["protected_read_modeled"] is False
    assert any(o["id"] == "preserve_approved_read" and o["status"] == "unresolved" for o in run_unmodeled["obligations"])

    # Empty graph run -> also unresolved & blocked
    r_no_graph, _ = coord.start_run(workspace_id="ws-1", finding=f_payroll, scan_id="s1", source_revision=base_sha, graph={"nodes": [], "edges": []}, inventory=pipe["inventory"])
    r_no_graph = coord.submit_owner_decision(
        run_id=r_no_graph["run_id"], workspace_id="ws-1", expected_revision=r_no_graph["revision"],
        decision="confirmed", actor="maya", intended_access="private", principal="payroll-monthly-reporter",
    )
    assert r_no_graph["status"] == "blocked"
    assert r_no_graph["verification"]["checks"]["protected_read_modeled"] is False

    # Back to valid run: confirm -> approve
    run = coord.submit_owner_decision(
        run_id=run_unmodeled["run_id"], workspace_id="ws-1", expected_revision=run_unmodeled["revision"],
        decision="confirmed", actor="maya", intended_access="private", principal="payroll-monthly-reporter", graph_ctx=graph_ctx,
    )
    art = run["diff_artifact"]
    # Mismatched destination_repo rejected at review approval
    with pytest.raises(PermissionError):
        coord.approve_review(
            run_id=run["run_id"], workspace_id="ws-1", expected_revision=run["revision"],
            reviewer="alex", reviewer_role="security_reviewer", diff_hash=art["diff_hash"],
            proposal_digest_val=art["proposal_digest"], destination_repo="wrong-org/wrong-repo",
        )
    # Digest mismatch rejected
    with pytest.raises(WorkflowConflictError):
        coord.approve_review(
            run_id=run["run_id"], workspace_id="ws-1", expected_revision=run["revision"],
            reviewer="alex", reviewer_role="security_reviewer", diff_hash="tampered", proposal_digest_val=art["proposal_digest"],
        )

    run = coord.approve_review(
        run_id=run["run_id"], workspace_id="ws-1", expected_revision=run["revision"],
        reviewer="alex", reviewer_role="security_reviewer", diff_hash=art["diff_hash"], proposal_digest_val=art["proposal_digest"],
    )

    # Stale expected_revision rejected
    with pytest.raises(WorkflowConflictError):
        coord.publish_draft(
            run_id=run["run_id"], workspace_id="ws-1", expected_revision=run["revision"] - 1,
            reviewer="alex", reviewer_role="security_reviewer", publish_mode="local_branch",
        )
    # Revoked reviewer & repo mismatch rejected
    with pytest.raises(PermissionError):
        coord.publish_draft(
            run_id=run["run_id"], workspace_id="ws-1", expected_revision=run["revision"],
            reviewer="alex", reviewer_role="security_reviewer", publish_mode="local_branch", revoked_reviewers={"alex"},
        )
    with pytest.raises(PermissionError):
        coord.publish_draft(
            run_id=run["run_id"], workspace_id="ws-1", expected_revision=run["revision"],
            reviewer="alex", reviewer_role="security_reviewer", publish_mode="draft_pr", allowlisted_repo="other-org/other-repo",
        )

    # Changing owner intent invalidates previous approval
    run_reintent = coord.submit_owner_decision(
        run_id=run["run_id"], workspace_id="ws-1", expected_revision=run["revision"],
        decision="confirmed", actor="maya", intended_access="private", principal="payroll-monthly-reporter", rationale="updated intent", graph_ctx=graph_ctx,
    )
    assert run_reintent["review_approval"] is None and run_reintent["status"] == "ready_for_review"
    run_reintent = coord.approve_review(
        run_id=run_reintent["run_id"], workspace_id="ws-1", expected_revision=run_reintent["revision"],
        reviewer="alex", reviewer_role="security_reviewer",
        diff_hash=run_reintent["diff_artifact"]["diff_hash"],
        proposal_digest_val=run_reintent["diff_artifact"]["proposal_digest"],
    )

    # Base branch drift marks a local publication stale.
    (repo_dir / "README.md").write_text("base drift\n", encoding="utf-8")
    _git(repo_dir, "add", "README.md")
    _git(repo_dir, "commit", "-m", "Base branch moved")
    with pytest.raises(WorkflowConflictError, match="stale"):
        coord.publish_draft(
            run_id=run_reintent["run_id"], workspace_id="ws-1", expected_revision=run_reintent["revision"],
            reviewer="alex", reviewer_role="security_reviewer", publish_mode="local_branch",
        )
    assert coord.store.get_run(run_reintent["run_id"], workspace_id="ws-1")["status"] == "stale"

    # Out-of-scope file refusal in isolated git commit helper
    bad_patch = "diff --git a/README.md b/README.md\n--- a/README.md\n+++ b/README.md\n@@ -1 +1 @@\n-base drift\n+hack\n"
    res_bad = prepare_isolated_commit(
        repo_dir, base_sha=base_sha, patch_text=bad_patch, expected_files=["README.md"], branch="argus/bad", commit_message="bad"
    )
    assert not res_bad["ok"] and "out-of-scope" in res_bad["error"].lower()


@needs_git
def test_github_base_check_refuses_local_only_commit_and_unavailable_origin(tmp_path):
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    (repo_dir / "main.tf").write_text("# pinned source\n", encoding="utf-8")
    bare_dir = tmp_path / "remote.git"
    url = "https://github.com/example/infrastructure.git"
    published = _init_git_repo(repo_dir, bare_dir, remote_url_alias=url)
    _git(repo_dir, "commit", "--allow-empty", "-m", "Local-only fixture")
    local = _git(repo_dir, "rev-parse", "HEAD").stdout.strip()
    coord = WorkflowCoordinator(WorkflowStore(tmp_path / "wf.sqlite"))
    run = {"repo_meta": {"repo_root": str(repo_dir), "repo_url": url, "base_branch": "main", "base_sha": local}}
    test_api = "http://127.0.0.1:1"

    assert coord.github_base_status(run, api_base=test_api) == {
        "base_branch": "main", "pinned_sha": local, "remote_sha": published, "matches": False,
    }
    _git(repo_dir, "push", "origin", "main")
    assert coord.github_base_status(run, api_base=test_api)["matches"] is True
    _git(repo_dir, "remote", "set-url", "--push", "origin", str(tmp_path / "unreachable.git"))
    with pytest.raises(WorkflowConflictError, match="Could not read GitHub base branch"):
        coord.github_base_status(run, api_base=test_api)


@needs_git
def test_http_api_cross_workspace_isolation_and_post_cancel_effect(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGUS_RUNTIME_MODE", "local_agent")
    monkeypatch.setenv("ARGUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ARGUS_DISABLE_GIT_CREDENTIAL", "1")
    repo_dir = _create_synthetic_org_repo(tmp_path / "repo")
    bare_dir = tmp_path / "remote.git"
    _init_git_repo(repo_dir, bare_dir, remote_url_alias="https://github.com/Open-Sauced-CODE/SyntheticClient.git")

    old_store = STATE.store
    STATE.store = LocalStateStore(tmp_path / "data" / "argus_state.db")
    STATE.reset()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), ArgusAppHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    try:
        code, scan = _api(base, "/api/scan/terraform", "POST", {"directory": str(repo_dir), "region": "ap-south-1"})
        assert code == 200, scan
        _, findings = _api(base, "/api/findings")
        target = next(f for f in findings if f["resource_name"] == "northstar-payroll-staging" and f["rule_id"] == "cis.s3_public_access_block")

        c_run, start_res = _api(base, "/api/workflows/runs", "POST", {"finding_id": target["finding_id"], "idempotency_key": "idem-http-1"})
        assert c_run == 201, start_res
        run = start_res["run"]
        ev_id = run["investigation"]["evidence_id"]

        # Missing or null expected_revision must be rejected on state-changing HTTP endpoints
        assert _api(base, f"/api/workflows/runs/{run['run_id']}/owner-decision", "POST", {"decision": "unknown", "actor": "maya"})[0] == 400
        assert _api(base, f"/api/workflows/runs/{run['run_id']}/owner-decision", "POST", {"expected_revision": None, "decision": "unknown", "actor": "maya"})[0] == 400

        # Create idempotent entry in workspace A, then verify workspace B cannot replay it via Idempotency-Key
        idem_payload = {"expected_revision": run["revision"], "decision": "unknown", "actor": "maya", "idempotency_key": "shared-idem-k1"}
        c_ok, r_ok = _api(base, f"/api/workflows/runs/{run['run_id']}/owner-decision", "POST", idem_payload)
        assert c_ok == 200
        run = r_ok["run"]

        # Switch active workspace -> cross-workspace access is strictly forbidden (even with matching idempotency_key!)
        orig_scan_key = STATE.scan_key
        STATE.scan_key = {"kind": "terraform", "params": {"directory": "/other/project"}}
        assert _api(base, f"/api/workflows/runs/{run['run_id']}")[0] == 403
        assert _api(base, f"/api/workflows/runs/{run['run_id']}/evidence/{ev_id}")[0] == 403
        assert _api(base, f"/api/workflows/runs/{run['run_id']}/owner-decision", "POST", idem_payload)[0] == 403
        assert _api(base, f"/api/workflows/runs/{run['run_id']}/cancel", "POST", {"expected_revision": run["revision"], "actor": "other"})[0] == 403
        STATE.scan_key = orig_scan_key

        # Post-cancellation late effect recording
        coord = STATE.workflow_coordinator()
        r_own = coord.submit_owner_decision(
            run_id=run["run_id"], workspace_id=run["workspace_id"], expected_revision=run["revision"],
            decision="confirmed", actor="maya", intended_access="private", principal="payroll-monthly-reporter",
            graph_ctx=(STATE.remediation_ctx or {}).get("graph_ctx"),
        )
        r_app = coord.approve_review(
            run_id=run["run_id"], workspace_id=run["workspace_id"], expected_revision=r_own["revision"],
            reviewer="alex", reviewer_role="security_reviewer",
            diff_hash=r_own["diff_artifact"]["diff_hash"],
            proposal_digest_val=r_own["diff_artifact"]["proposal_digest"],
        )

        # Simulate cancellation occurring concurrently right while push_and_open_draft_pr is running
        import local_engine.workflow_engine as we

        orig_push = we.push_and_open_draft_pr

        def cancelling_push(*args, **kwargs):
            res = orig_push(*args, **kwargs)
            coord.cancel_run(run_id=run["run_id"], workspace_id=run["workspace_id"], expected_revision=r_app["revision"], actor="soc-lead", reason="Cancelled mid-flight")
            return res

        monkeypatch.setattr(we, "push_and_open_draft_pr", cancelling_push)
        with pytest.raises(WorkflowConflictError, match="cancelled while publication was in flight"):
            coord.publish_draft(
                run_id=run["run_id"], workspace_id=run["workspace_id"], expected_revision=r_app["revision"],
                reviewer="alex", reviewer_role="security_reviewer", publish_mode="local_branch",
            )
        cancelled_run = coord.store.get_run(run["run_id"], workspace_id=run["workspace_id"])
        assert cancelled_run["status"] == "cancelled"
        assert cancelled_run["publication"]["completed_after_cancel"] is True
        assert any(e["status"] == "completed_after_cancel" for e in cancelled_run["effects"])
    finally:
        srv.shutdown()
        srv.server_close()
        STATE.store = old_store
        STATE.reset()


def test_retrieval_scope_withdrawal_and_ollama_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGUS_DATA_DIR", str(tmp_path / "data"))
    reg = RetrievalRegistry()

    # Role & workspace scoping
    res_ok = reg.query(workspace_id="ws-a", role="security_reviewer", rule_id="cis.s3_public_access_block", resource_type="AWSS3Bucket")
    assert len(res_ok["admitted"]) == 3
    reg.add_doc(
        {
            "doc_id": "ref-ws-b-only",
            "version": 1,
            "publisher": "Tenant B",
            "rule_ids": ["cis.s3_public_access_block"],
            "resource_types": ["AWSS3Bucket"],
            "workspace_scope": "ws-b",
            "allowed_roles": ["security_reviewer"],
            "effective_from": "2026-01-01T00:00:00Z",
            "expires_at": "2028-01-01T00:00:00Z",
            "withdrawn": False,
            "title": "Tenant B private note",
            "excerpt": "Secret tenant B note",
        }
    )
    res_ws_a = reg.query(workspace_id="ws-a", role="security_reviewer", rule_id="cis.s3_public_access_block", resource_type="AWSS3Bucket")
    assert all(d["doc_id"] != "ref-ws-b-only" for d in res_ws_a["admitted"])
    assert reg.dereference("ref-ws-b-only", workspace_id="ws-a", role="security_reviewer") is None

    # Withdrawal invalidates both query and dereference
    assert reg.withdraw("ref-s3-pab-runbook-v1") is True
    assert reg.dereference("ref-s3-pab-runbook-v1", workspace_id="ws-a", role="security_reviewer") is None

    # Ollama offline / malformed candidate falls back cleanly to T0 without unapproved model substitution
    repo_dir = _create_synthetic_org_repo(tmp_path / "repo")
    scan_res, pipe, merged, graph_ctx = _scan_to_coordinator_inputs(repo_dir)
    f_payroll = next(f for f in merged if f["resource_name"] == "northstar-payroll-staging" and f["rule_id"] == "cis.s3_public_access_block")

    coord = WorkflowCoordinator(WorkflowStore(tmp_path / "data" / "wf.sqlite"), retrieval=reg)
    r1, _ = coord.start_run(workspace_id="ws-a", finding=f_payroll, scan_id="s1", source_revision="rev1", graph=pipe["graph"], inventory=pipe["inventory"], execution_profile="ollama")
    r1 = coord.submit_owner_decision(
        run_id=r1["run_id"], workspace_id="ws-a", expected_revision=r1["revision"],
        decision="confirmed", actor="maya", intended_access="private", principal="payroll-monthly-reporter",
        execution_profile="ollama", graph_ctx=graph_ctx,
        ollama_status_override={"running": False, "argus_sft_ready": False},
    )
    assert r1["status"] == "ready_for_review", (r1.get("candidate"), r1.get("verification"))
    assert r1["candidate"]["tier_used"] == "T0"
    assert "unavailable" in r1["candidate"]["fallback_reason"].lower()

    # Malformed/disallowed candidate from model cannot bypass contract -> falls back to T0
    r2, _ = coord.start_run(workspace_id="ws-a", finding=f_payroll, scan_id="s1", source_revision="rev1", graph=pipe["graph"], inventory=pipe["inventory"], execution_profile="ollama")
    r2 = coord.submit_owner_decision(
        run_id=r2["run_id"], workspace_id="ws-a", expected_revision=r2["revision"],
        decision="confirmed", actor="maya", intended_access="private", principal="payroll-monthly-reporter",
        execution_profile="ollama", graph_ctx=graph_ctx,
        ollama_status_override={"running": True, "argus_sft_ready": True},
        ollama_generator=lambda _rec, _model: [{"finding_id": "WRONG", "resource_ref": "BUCKET_1", "ops": [{"op": "add_policy_statement"}]}],
    )
    assert r2["candidate"]["tier_used"] == "T0"
    assert "no contract-valid patch-ir" in r2["candidate"]["fallback_reason"].lower()

    # ARGUS_OLLAMA_ENABLED=0 blocks Ollama invocation completely and falls back cleanly to T0
    monkeypatch.setenv("ARGUS_OLLAMA_ENABLED", "0")
    called_when_disabled = []
    r3, _ = coord.start_run(workspace_id="ws-a", finding=f_payroll, scan_id="s1", source_revision="rev1", graph=pipe["graph"], inventory=pipe["inventory"], execution_profile="ollama")
    r3 = coord.submit_owner_decision(
        run_id=r3["run_id"], workspace_id="ws-a", expected_revision=r3["revision"],
        decision="confirmed", actor="maya", intended_access="private", principal="payroll-monthly-reporter",
        execution_profile="ollama", graph_ctx=graph_ctx,
        ollama_status_override={"running": True, "argus_sft_ready": True},
        ollama_generator=lambda _rec, _model: called_when_disabled.append(True) or [],
    )
    assert not called_when_disabled
    assert r3["candidate"]["tier_used"] == "T0"
    assert "argus_ollama_enabled=0" in r3["candidate"]["fallback_reason"].lower()
    monkeypatch.delenv("ARGUS_OLLAMA_ENABLED", raising=False)


@needs_git
def test_worker_timeout_nonblocking_and_local_branch_rescan_and_post_publish_lock(tmp_path, monkeypatch):
    import time
    import local_engine.workflow_engine as we

    monkeypatch.setenv("ARGUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ARGUS_DISABLE_GIT_CREDENTIAL", "1")
    repo_dir = _create_synthetic_org_repo(tmp_path / "repo")
    bare_dir = tmp_path / "remote.git"
    base_sha = _init_git_repo(repo_dir, bare_dir, remote_url_alias="https://github.com/Open-Sauced-CODE/SyntheticClient.git")
    _, pipe, merged, graph_ctx = _scan_to_coordinator_inputs(repo_dir)
    f_payroll = next(f for f in merged if f["resource_name"] == "northstar-payroll-staging" and f["rule_id"] == "cis.s3_public_access_block")

    coord = WorkflowCoordinator(WorkflowStore(tmp_path / "data" / "wf.sqlite"))

    # Worker timeout must fail promptly without waiting for a hung thread
    orig_inv = we.run_investigation_worker

    def slow_inv(**kwargs):
        time.sleep(2.5)
        return orig_inv(**kwargs)

    monkeypatch.setattr(we, "run_investigation_worker", slow_inv)
    t0 = time.monotonic()
    r_to, _ = coord.start_run(
        workspace_id="ws-t", finding=f_payroll, scan_id="s1", source_revision=base_sha,
        graph=pipe["graph"], inventory=pipe["inventory"], worker_timeout_sec=0.05,
    )
    elapsed = time.monotonic() - t0
    assert elapsed < 1.5, f"start_run blocked on hung worker ({elapsed:.2f}s)"
    assert r_to["status"] == "failed"
    assert "TimeoutError" in (r_to.get("worker_error") or "")
    monkeypatch.setattr(we, "run_investigation_worker", orig_inv)

    # local_branch mode with remote origin URL still verifies cleanly from repo_root, and post-publish owner decision is blocked
    r_loc, _ = coord.start_run(
        workspace_id="ws-t", finding=f_payroll, scan_id="s1", source_revision=base_sha,
        graph=pipe["graph"], inventory=pipe["inventory"], repo_meta={"repo_root": str(repo_dir), "base_branch": "main", "commit_full": base_sha},
    )
    r_loc = coord.submit_owner_decision(
        run_id=r_loc["run_id"], workspace_id="ws-t", expected_revision=r_loc["revision"],
        decision="confirmed", actor="maya", intended_access="private", principal="payroll-monthly-reporter", graph_ctx=graph_ctx,
    )
    r_loc = coord.approve_review(
        run_id=r_loc["run_id"], workspace_id="ws-t", expected_revision=r_loc["revision"],
        reviewer="alex", reviewer_role="security_reviewer",
        diff_hash=r_loc["diff_artifact"]["diff_hash"], proposal_digest_val=r_loc["diff_artifact"]["proposal_digest"],
    )
    r_loc = coord.publish_draft(
        run_id=r_loc["run_id"], workspace_id="ws-t", expected_revision=r_loc["revision"],
        reviewer="alex", reviewer_role="security_reviewer", publish_mode="local_branch",
    )
    assert r_loc["status"] == "branch_pushed" and not r_loc["publication"]["pushed"]
    r_loc = coord.verify_source_commit(
        run_id=r_loc["run_id"], workspace_id="ws-t", expected_revision=r_loc["revision"],
    )
    assert r_loc["status"] == "source_verified" and r_loc["closure"]["source_verified"] is True

    with pytest.raises(WorkflowConflictError, match="Cannot modify owner intent"):
        coord.submit_owner_decision(
            run_id=r_loc["run_id"], workspace_id="ws-t", expected_revision=r_loc["revision"],
            decision="rejected", actor="maya",
        )


def test_real_ollama_argus_m1_sft_when_available(tmp_path, monkeypatch):
    o_st = check_ollama_status()
    if not (o_st.get("running") and o_st.get("argus_sft_ready")):
        pytest.skip("argus-m1-sft is not running locally; skipping live Ollama smoke test.")
    monkeypatch.setenv("ARGUS_DATA_DIR", str(tmp_path / "data"))
    repo_dir = _create_synthetic_org_repo(tmp_path / "repo")
    _, pipe, merged, graph_ctx = _scan_to_coordinator_inputs(repo_dir)
    f_payroll = next(f for f in merged if f["resource_name"] == "northstar-payroll-staging" and f["rule_id"] == "cis.s3_public_access_block")

    coord = WorkflowCoordinator(WorkflowStore(tmp_path / "data" / "wf.sqlite"))
    run, _ = coord.start_run(workspace_id="ws-ol", finding=f_payroll, scan_id="s1", source_revision="rev1", graph=pipe["graph"], inventory=pipe["inventory"], execution_profile="ollama")
    run = coord.submit_owner_decision(
        run_id=run["run_id"], workspace_id="ws-ol", expected_revision=run["revision"],
        decision="confirmed", actor="maya", intended_access="private", principal="payroll-monthly-reporter",
        execution_profile="ollama", graph_ctx=graph_ctx,
    )
    assert run["status"] == "ready_for_review", (run.get("candidate"), run.get("verification"))
    assert run["candidate"]["model_metadata"]["model_name"] == APPROVED_OLLAMA_MODEL
    assert run["candidate"]["model_metadata"]["model_digest"]
    assert run["verification"]["eligible_for_pr"] is True


@needs_git
def test_independent_variation_module_and_naming_generalizes(tmp_path, monkeypatch):
    """Varied directory layout, locals, variable names, and resource labels generalize cleanly."""
    monkeypatch.setenv("ARGUS_DATA_DIR", str(tmp_path / "data"))
    root = tmp_path / "alt_org"
    (root / "infra" / "eu_ledger").mkdir(parents=True)
    (root / ".argus").mkdir(parents=True)
    (root / ".argus" / "ownership.json").write_text(
        json.dumps(
            {
                "buckets": {
                    "helvetia-ledger-exports-qa": {
                        "accountable_owner": "claire.dubois@helvetia.example",
                        "environment": "qa",
                        "intended_access": "private",
                        "approved_readers": ["ledger-exporter-svc"],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    (root / "infra" / "eu_ledger" / "storage.tf").write_text(
        '''
locals {
  svc_name = "ledger-exports"
  env_tag  = "qa"
}

resource "aws_s3_bucket" "ledger_export" {
  bucket = "helvetia-${local.svc_name}-${local.env_tag}"
  tags = {
    DataClassification = "confidential"
    Environment        = local.env_tag
  }
}

resource "aws_s3_bucket_public_access_block" "ledger_pab" {
  bucket                  = aws_s3_bucket.ledger_export.id
  block_public_acls       = true
  block_public_policy     = false
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_iam_role" "svc_role" {
  name = "ledger-exporter-svc"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "lambda.amazonaws.com" } }]
  })
}

resource "aws_iam_policy" "svc_read" {
  name = "ledger-exporter-read"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["s3:GetObject"]
      Resource = "${aws_s3_bucket.ledger_export.arn}/*"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "svc_attach" {
  role       = aws_iam_role.svc_role.name
  policy_arn = aws_iam_policy.svc_read.arn
}
''',
        encoding="utf-8",
    )
    bare_dir = tmp_path / "alt_remote.git"
    base_sha = _init_git_repo(root, bare_dir, remote_url_alias="https://github.com/Helvetia/ledger.git")
    scan_res, pipe, merged, graph_ctx = _scan_to_coordinator_inputs(root)
    f_var = next(f for f in merged if f["resource_name"] == "helvetia-ledger-exports-qa" and f["rule_id"] == "cis.s3_public_access_block")

    coord = WorkflowCoordinator(WorkflowStore(tmp_path / "data" / "wf.sqlite"))
    run, _ = coord.start_run(workspace_id="ws-alt", finding=f_var, scan_id="s-alt", source_revision=base_sha, graph=pipe["graph"], inventory=pipe["inventory"])
    assert any(r["principal"] == "ledger-exporter-svc" for r in run["investigation"]["reader_principals"])
    run = coord.submit_owner_decision(
        run_id=run["run_id"], workspace_id="ws-alt", expected_revision=run["revision"],
        decision="confirmed", actor="claire.dubois@helvetia.example", intended_access="private", principal="ledger-exporter-svc",
        graph_ctx=graph_ctx,
    )
    assert run["status"] == "ready_for_review", (run.get("candidate"), run.get("verification"))
    assert run["diff_artifact"]["tracked_files"] == ["infra/eu_ledger/storage.tf"]
    run = coord.approve_review(
        run_id=run["run_id"], workspace_id="ws-alt", expected_revision=run["revision"],
        reviewer="sec-lead", reviewer_role="security_lead",
        diff_hash=run["diff_artifact"]["diff_hash"],
        proposal_digest_val=run["diff_artifact"]["proposal_digest"],
    )
    gh_state = _FakeGitHubState(bare_dir, fail_first_post=False)
    server, api_url = _start_fake_github(gh_state)
    try:
        run = coord.publish_draft(
            run_id=run["run_id"], workspace_id="ws-alt", expected_revision=run["revision"],
            reviewer="sec-lead", reviewer_role="security_lead", publish_mode="draft_pr", api_base=api_url,
            token="test-token-only",
        )
        assert run["status"] == "draft_pr_opened"
    finally:
        server.shutdown()
        server.server_close()
    run = coord.verify_source_commit(
        run_id=run["run_id"], workspace_id="ws-alt", expected_revision=run["revision"], repo_source=str(bare_dir),
    )
    assert run["closure"]["source_verified"] is True


def test_no_hardcoded_demo_identifiers_in_product_code():
    """ARGUS runtime product code must remain repo-agnostic with no hardcoded demo org/bucket literals."""
    import re
    argus_root = Path(__file__).resolve().parents[1]
    bad_hits = []
    for sub in ("local_engine", "backend", "dashboard/src"):
        for p in (argus_root / sub).rglob("*"):
            if p.is_file() and p.suffix in (".py", ".ts", ".tsx", ".css"):
                txt = p.read_text(encoding="utf-8", errors="ignore")
                if re.search(r"northstar|Argus-Demo_Org", txt, re.I):
                    bad_hits.append(str(p.relative_to(argus_root)))
    assert not bad_hits, f"Hardcoded demo identifier found in product code: {bad_hits}"


@needs_git
def test_async_agent_trace_and_pr_merge_resolves_finding_and_approval(tmp_path, monkeypatch):
    """Async agent trace streams dynamically for arbitrary repos, and syncing a merged PR moves finding to Verified."""
    import time
    monkeypatch.setenv("ARGUS_RUNTIME_MODE", "local_agent")
    monkeypatch.setenv("ARGUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ARGUS_DISABLE_GIT_CREDENTIAL", "1")

    # Build a completely unrelated arbitrary org repo (zero northstar/payroll references)
    repo_dir = tmp_path / "kaveri_fin"
    (repo_dir / ".argus").mkdir(parents=True)
    (repo_dir / "infra").mkdir(parents=True)
    (repo_dir / ".argus" / "ownership.json").write_text(
        json.dumps(
            {
                "buckets": {
                    "kaveri-settlement-uat": {
                        "accountable_owner": "ananya@kaveri.example",
                        "environment": "uat",
                        "intended_access": "private",
                        "approved_readers": ["kaveri-recon-job"],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    (repo_dir / "infra" / "storage.tf").write_text(
        '''
resource "aws_s3_bucket" "recon" {
  bucket = "kaveri-settlement-uat"
  tags = {
    DataClassification = "confidential"
    Environment        = "uat"
  }
}

resource "aws_s3_bucket_public_access_block" "recon_pab" {
  bucket                  = aws_s3_bucket.recon.id
  block_public_acls       = true
  block_public_policy     = false
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_iam_role" "recon_job" {
  name = "kaveri-recon-job"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "ecs-tasks.amazonaws.com" } }]
  })
}

resource "aws_iam_policy" "recon_read" {
  name = "kaveri-recon-read"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["s3:GetObject"]
      Resource = "${aws_s3_bucket.recon.arn}/*"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "recon_attach" {
  role       = aws_iam_role.recon_job.name
  policy_arn = aws_iam_policy.recon_read.arn
}
''',
        encoding="utf-8",
    )
    bare_dir = tmp_path / "kaveri_remote.git"
    _init_git_repo(repo_dir, bare_dir, remote_url_alias="https://github.com/KaveriFin/kaveri-infra.git")

    gh_state = _FakeGitHubState(bare_dir, fail_first_post=False)
    gh_srv, gh_url = _start_fake_github(gh_state)
    monkeypatch.setenv("ARGUS_GITHUB_TOKEN", "test-token-only")
    monkeypatch.setenv("ARGUS_GITHUB_API_URL", gh_url)
    old_store = STATE.store
    old_wf_cache = dict(STATE._wf_cache)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), ArgusAppHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        STATE.store = LocalStateStore(tmp_path / "data" / "state.sqlite")
        STATE._wf_cache.clear()
        STATE.reset()

        code, scan_resp = _api(base, "/api/scan/terraform", "POST", {"directory": str(repo_dir), "region": "ap-south-1"})
        assert code == 200 and scan_resp.get("findings_count", 0) > 0

        _, findings_before = _api(base, "/api/findings")
        f_recon = next(f for f in findings_before if f["rule_id"] == "cis.s3_public_access_block")
        fid = f_recon["finding_id"]

        # Start workflow asynchronously -> returns investigating/awaiting with live agent_trace steps
        code, start_resp = _api(
            base,
            "/api/workflows/runs",
            "POST",
            {"finding_id": fid, "execution_profile": "rules_only", "async_mode": True, "step_delay_sec": 0.05},
        )
        assert code == 201
        run = start_resp["run"]
        assert len(run.get("agent_trace") or []) >= 2

        for _ in range(50):
            _, cur = _api(base, f"/api/workflows/runs/{run['run_id']}")
            if cur["status"] == "awaiting_owner":
                run = cur
                break
            time.sleep(0.05)
        assert run["status"] == "awaiting_owner"
        trace_ids = [s["step_id"] for s in (run.get("agent_trace") or [])]
        assert trace_ids[:4] == ["coord_scope", "investigation", "source_ownership", "evidence_join"]
        assert run["agent_trace"][1]["updated_at"] <= run["agent_trace"][2]["started_at"]
        assert any("kaveri" in (s.get("thought") or "").lower() for s in run["agent_trace"])
        assert not any("northstar" in json.dumps(s).lower() for s in run["agent_trace"])

        # Async owner decision -> transitions to ready_for_review with repair_draft + independent_verify trace
        code, dec_resp = _api(
            base,
            f"/api/workflows/runs/{run['run_id']}/owner-decision",
            "POST",
            {
                "expected_revision": run["revision"],
                "decision": "confirmed",
                "actor": "ananya@kaveri.example",
                "intended_access": "private",
                "principal": "kaveri-recon-job",
                "async_mode": True,
                "step_delay_sec": 0.05,
            },
        )
        assert code == 200
        for _ in range(50):
            _, cur = _api(base, f"/api/workflows/runs/{run['run_id']}")
            if cur["status"] == "ready_for_review":
                run = cur
                break
            time.sleep(0.05)
        assert run["status"] == "ready_for_review"
        trace_ids2 = [s["step_id"] for s in (run.get("agent_trace") or [])]
        assert {"repair_draft", "independent_verify"} <= set(trace_ids2)

        # Approve & publish Draft PR against fake GitHub + local bare remote
        art = run["diff_artifact"]
        code, app_resp = _api(
            base,
            f"/api/workflows/runs/{run['run_id']}/review-approve",
            "POST",
            {
                "expected_revision": run["revision"],
                "reviewer": "sec-reviewer",
                "reviewer_role": "security_reviewer",
                "diff_hash": art["diff_hash"],
                "proposal_digest": art["proposal_digest"],
            },
        )
        assert code == 200
        run = app_resp["run"]

        code, live_base = _api(base, f"/api/workflows/runs/{run['run_id']}/github-base")
        assert code == 200 and live_base["matches"] is True
        assert live_base["remote_sha"] == run["source_revision"]

        # Ensure approval queue no longer treats it as NEEDS_APPROVAL
        _, q_after_app = _api(base, "/api/approval-queue")
        assert all(i["finding_id"] != fid for i in q_after_app.get("items") or [])

        code, pub_resp = _api(
            base,
            f"/api/workflows/runs/{run['run_id']}/publish",
            "POST",
            {
                "expected_revision": run["revision"],
                "reviewer": "sec-reviewer",
                "reviewer_role": "security_reviewer",
                "publish_mode": "draft_pr",
                "allowlisted_repo": "KaveriFin/kaveri-infra",
            },
        )
        assert code == 200
        run = pub_resp["run"]
        assert run["status"] == "draft_pr_opened"
        pr_branch = run["publication"]["branch"]

        # Merge PR branch into bare_dir/main and mark fake GitHub PR merged
        pr_sha = _git(bare_dir, "rev-parse", f"refs/heads/{pr_branch}").stdout.strip()
        _git(bare_dir, "branch", "-f", "main", pr_sha)
        pr_rec = gh_state.prs[-1]
        pr_rec["merged"] = True
        pr_rec["draft"] = False
        pr_rec["state"] = "closed"
        pr_rec["merge_commit_sha"] = pr_sha
        pr_rec["merged_at"] = "2026-12-11T12:00:00Z"
        pr_rec["merged_by"] = {"login": "repo-admin"}

        code, sync_resp = _api(
            base,
            f"/api/workflows/runs/{run['run_id']}/sync-pr",
            "POST",
            {"expected_revision": run["revision"], "repo_source": str(bare_dir)},
        )
        assert code == 200
        synced = sync_resp["run"]
        assert synced["closure"]["pr_merged"] is True
        assert synced["closure"]["source_verified"] is True
        assert synced["status"] == "source_verified"
        assert any(s["step_id"] == "sync_pr" and s["status"] == "completed" for s in (synced.get("agent_trace") or []))

        # Finding is now removed from open Problems and Pending Approvals, and shown under Fixed / Verified
        _, findings_after = _api(base, "/api/findings")
        assert all(f["finding_id"] != fid for f in findings_after)
        _, q_after_merge = _api(base, "/api/approval-queue")
        assert all(i["finding_id"] != fid for i in q_after_merge.get("items") or [])
        _, incl_ver = _api(base, "/api/findings?include_verified=true")
        ver_list = incl_ver.get("verified_findings") or []
        v_hit = next((v for v in ver_list if v["finding_id"] == fid), None)
        assert v_hit is not None and v_hit["remediation_status"] == "VERIFIED"
    finally:
        gh_srv.shutdown()
        gh_srv.server_close()
        srv.shutdown()
        srv.server_close()
        STATE.store = old_store
        STATE._wf_cache.clear()
        STATE._wf_cache.update(old_wf_cache)
        STATE.reset()

