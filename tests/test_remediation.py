"""Tests for local_engine.remediation: real patches, safe PR branches, AWS CLI fixes."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from local_engine import remediation
from local_engine.hcl_writer import export_finding_patch, render_hcl_diff
from local_engine.remediation import (
    aws_cli_fix,
    build_unified_patch,
    export_patch_file,
    github_compare_url,
    github_repo_from_remote,
    open_pull_request,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DIR = REPO_ROOT / "testbeds" / "sample_dpdp_infra"
GIT = shutil.which("git")
needs_git = pytest.mark.skipif(GIT is None, reason="git is not installed")

FAKE_CONSTANTS = ("10.0.0.0/16", "central-dpdp-audit-logs", "days = 180")

BUCKET_HCL = '''resource "aws_s3_bucket" "records" {
  bucket = "acme-citizen-records"
}
'''


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run([GIT, "-C", str(cwd), *args], capture_output=True, text=True, check=check, timeout=60)


def _git_apply(cwd: Path, patch: str, *extra: str) -> subprocess.CompletedProcess:
    # core.autocrlf=false: the result must depend on the patch, not on the developer's git config (Windows installs
    # often set autocrlf=true, which makes `git apply` rewrite an LF file with CRLF).
    return subprocess.run([GIT, "-c", "core.autocrlf=false", "-C", str(cwd), "apply", *extra, "-"],
                          input=patch.encode("utf-8"), capture_output=True, timeout=60)


def _finding(source: Path, rule_id: str, name: str, hcl: str = "", ops=None, **extra):
    f = {
        "finding_id": extra.pop("finding_id", "F-TEST-001"),
        "rule_id": rule_id,
        "resource_name": name,
        "resource_type": extra.pop("resource_type", "AWSS3Bucket"),
        "source_file": str(source),
        "hcl_before": hcl,
        "escalated": False,
        "auto_apply_status": "NEEDS_APPROVAL",
        "patch_ir": {"finding_id": "F-TEST-001", "resource_ref": "BUCKET_1",
                     "ops": ops or [{"op": "set_attr", "attr": "x", "value": True}], "rationale_ref": rule_id},
    }
    f.update(extra)
    return f


def _write(path: Path, text: str, eol: str = "\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.replace("\n", eol).encode("utf-8"))
    return path


def _assert_applies(directory: Path, patch: str) -> None:
    if GIT is None:
        return
    cp = _git_apply(directory, patch, "--check")
    assert cp.returncode == 0, cp.stderr.decode()


EOLS = {"lf": "\n", "crlf": "\r\n"}


def _copy_sample(dest: Path, eol: str) -> Path:
    """Copy the sample infra with every .tf file set to one line ending.

    The repository stores LF and Windows checkouts with core.autocrlf get CRLF, so the copy is normalised: the
    tests then cover both endings on every platform instead of whichever one the checkout produced.
    """
    shutil.copytree(SAMPLE_DIR, dest)
    for tf in dest.rglob("*.tf"):
        text = tf.read_bytes().decode("utf-8").replace("\r\n", "\n")
        tf.write_bytes(text.replace("\n", eol).encode("utf-8"))
    return dest


# --------------------------------------------------------------------------------------------------
# build_unified_patch on the real sample infra (every rule type it produces)
# --------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module", params=sorted(EOLS))
def sample_findings(request, tmp_path_factory):
    from local_engine.pipeline_orchestrator import run_local_scan_pipeline
    from local_engine.scanners.terraform_scanner import scan_terraform_directory

    eol = EOLS[request.param]
    work = _copy_sample(tmp_path_factory.mktemp(f"sample_{request.param}") / "infra", eol)
    pipe = run_local_scan_pipeline(scan_terraform_directory(str(work), approved_regions=["ap-south-1"]))
    return work, pipe["findings"], eol


EXPECTED_SNIPPETS = {
    "dpdp.rule6a": 'resource "aws_s3_bucket_server_side_encryption_configuration" "citizen_kyc"',
    "cis.s3_default_encryption": 'sse_algorithm = "aws:kms"',
    "cis.s3_public_access_block": 'resource "aws_s3_bucket_public_access_block" "citizen_kyc"',
    "dpdp.rule6_public_exposure": "restrict_public_buckets = true",
    "dpdp.rule6_versioning": 'status = "Enabled"',
    "dpdp.rule6_logging": "target_bucket = var.argus_access_log_bucket",
    "dpdp.rule8_lifecycle": "days = var.argus_citizen_kyc_retention_days",
    "cis.sg_open_ingress": "cidr_blocks = var.argus_bastion_allowed_ingress_cidrs",
    "dpdp.rule6_sg_open_ingress": "-    cidr_blocks = [\"0.0.0.0/0\"]",
    "dpdp.rule6a_rds": "+  storage_encrypted = true",
    "dpdp.rule7_detection": "+  enable_logging = true",
}


def test_sample_patch_for_every_supported_rule(sample_findings):
    work, findings, eol = sample_findings
    seen = set()
    for f in findings:
        rule = f["rule_id"]
        if rule == "cis.iam_no_full_admin":
            continue
        res = build_unified_patch(f, allow_escalated=True)
        assert res["ok"], (rule, res["error"])
        patch = res["patch"]
        assert "@@ -" in patch and "--- a/main.tf" in patch and "+++ b/main.tf" in patch
        assert res["files"] == ["main.tf"]
        assert res["repo_root"] is None  # temp copy is not inside a git repo
        assert EXPECTED_SNIPPETS[rule] in patch.replace("\r", ""), rule
        for fake in FAKE_CONSTANTS:
            assert fake not in patch
        _assert_applies(work, patch)
        if GIT is not None:
            assert res["applies_cleanly"] is True
        if eol == "\r\n":
            assert "\r\n" in patch  # patch lines keep the file's CRLF
        else:
            assert "\r" not in patch
        seen.add(rule)
    assert set(EXPECTED_SNIPPETS) <= seen


def test_sample_escalated_findings_are_refused_by_default(sample_findings):
    _work, findings, _eol = sample_findings
    escalated = [f for f in findings if f["escalated"]]
    assert escalated
    for f in escalated:
        res = build_unified_patch(f)
        assert res["ok"] is False
        assert res["patch"] == ""
        assert res["error"]


def test_sample_iam_wildcard_is_unsupported(sample_findings):
    _work, findings, _eol = sample_findings
    iam = next(f for f in findings if f["rule_id"] == "cis.iam_no_full_admin")
    res = build_unified_patch(iam, allow_escalated=True)
    assert res["ok"] is False and "least-privilege" in res["error"]


@needs_git
@pytest.mark.parametrize("eol_name", sorted(EOLS))
def test_applying_patches_and_rescanning_clears_findings(tmp_path, eol_name):
    from local_engine.pipeline_orchestrator import run_local_scan_pipeline
    from local_engine.scanners.terraform_scanner import scan_terraform_directory

    eol = EOLS[eol_name]
    work = _copy_sample(tmp_path / "infra", eol)

    def scan():
        return run_local_scan_pipeline(scan_terraform_directory(str(work), approved_regions=["ap-south-1"]))["findings"]

    done = set()
    for _ in range(20):
        todo = [f for f in scan() if f["rule_id"] not in done and f["rule_id"] != "cis.iam_no_full_admin"]
        if not todo:
            break
        f = todo[0]
        done.add(f["rule_id"])
        res = build_unified_patch(f, allow_escalated=True)
        assert res["ok"], res["error"]
        cp = _git_apply(work, res["patch"])
        assert cp.returncode == 0, cp.stderr.decode()
    remaining = {f["rule_id"] for f in scan()}
    assert remaining == {"cis.iam_no_full_admin"}
    text = (work / "main.tf").read_bytes().decode("utf-8")
    assert text.count('variable "argus_access_log_bucket"') == 1
    if eol == "\r\n":
        assert "\n" not in text.replace("\r\n", "")  # still pure CRLF
    else:
        assert "\r" not in text  # still pure LF


# --------------------------------------------------------------------------------------------------
# In-place edits, variables, address resolution, line endings
# --------------------------------------------------------------------------------------------------

def test_existing_public_access_block_is_edited_in_place(tmp_path):
    src = _write(tmp_path / "main.tf", BUCKET_HCL + '''
resource "aws_s3_bucket_public_access_block" "records" {
  bucket = aws_s3_bucket.records.id

  block_public_acls   = true
  block_public_policy = false
}
''')
    pab_hcl = 'resource "aws_s3_bucket_public_access_block" "records" {\n  bucket = aws_s3_bucket.records.id\n}'
    res = build_unified_patch(_finding(src, "cis.s3_public_access_block", "acme-citizen-records", pab_hcl))
    assert res["ok"], res["error"]
    patch = res["patch"]
    assert patch.count('resource "aws_s3_bucket_public_access_block"') == 0  # no duplicate resource
    assert "-  block_public_policy = false" in patch
    assert "+  block_public_policy = true" in patch
    assert "+  ignore_public_acls" in patch and "+  restrict_public_buckets" in patch
    _assert_applies(tmp_path, patch)


def test_existing_companions_in_other_file_are_edited(tmp_path):
    _write(tmp_path / "buckets.tf", BUCKET_HCL)
    other = _write(tmp_path / "s3_settings.tf", '''resource "aws_s3_bucket_versioning" "records_v" {
  bucket = aws_s3_bucket.records.id
  versioning_configuration {
    status = "Suspended"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "records_sse" {
  bucket = aws_s3_bucket.records.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "none"
    }
  }
}
''')
    res = build_unified_patch(_finding(tmp_path / "buckets.tf", "dpdp.rule6_versioning", "acme-citizen-records",
                                       BUCKET_HCL))
    assert res["ok"], res["error"]
    assert res["files"] == ["s3_settings.tf"]
    assert '+    status = "Enabled"' in res["patch"]
    _assert_applies(tmp_path, res["patch"])

    res = build_unified_patch(_finding(tmp_path / "buckets.tf", "dpdp.rule6a", "acme-citizen-records", BUCKET_HCL,
                                       ops=[{"op": "set_attr", "attr": "encryption_algorithm", "value": "aws:kms"}]))
    assert res["ok"], res["error"]
    assert '+      sse_algorithm = "aws:kms"' in res["patch"]
    assert "aws_s3_bucket_server_side_encryption_configuration\" \"records\"" not in res["patch"]
    _assert_applies(tmp_path, res["patch"])
    assert other.read_text().count("Suspended") == 1  # build never writes the source


def test_bucket_resolved_by_variable_default_and_address(tmp_path):
    src = _write(tmp_path / "main.tf", '''variable "name" {
  default = "acme-kyc"
}

resource "aws_s3_bucket" "kyc" {
  bucket = var.name
}

resource "aws_s3_bucket" "other" {
  bucket = "something-else"
}
''')
    res = build_unified_patch(_finding(src, "dpdp.rule6_versioning", "acme-kyc"))
    assert res["ok"], res["error"]
    assert "bucket = aws_s3_bucket.kyc.id" in res["patch"]
    res = build_unified_patch(_finding(src, "dpdp.rule6_versioning", "unknown-name",
                                       resource_address="aws_s3_bucket.other"))
    assert res["ok"], res["error"]
    assert "bucket = aws_s3_bucket.other.id" in res["patch"]
    _assert_applies(tmp_path, res["patch"])


def test_legacy_inline_versioning_is_flipped(tmp_path):
    src = _write(tmp_path / "main.tf", '''resource "aws_s3_bucket" "old" {
  bucket = "legacy-bucket"
  versioning {
    enabled = false
  }
}
''')
    res = build_unified_patch(_finding(src, "dpdp.rule6_versioning", "legacy-bucket"))
    assert res["ok"], res["error"]
    assert "+    enabled = true" in res["patch"]
    assert "aws_s3_bucket_versioning" not in res["patch"]
    _assert_applies(tmp_path, res["patch"])


def test_bucket_with_count_is_refused(tmp_path):
    src = _write(tmp_path / "main.tf", '''resource "aws_s3_bucket" "many" {
  count  = 2
  bucket = "many-bucket"
}
''')
    res = build_unified_patch(_finding(src, "dpdp.rule6_versioning", "many-bucket"))
    assert res["ok"] is False and "count" in res["error"]


def test_existing_variable_is_not_redeclared(tmp_path):
    _write(tmp_path / "variables.tf", '''variable "argus_access_log_bucket" {
  type = string
}
''')
    src = _write(tmp_path / "main.tf", BUCKET_HCL)
    res = build_unified_patch(_finding(src, "dpdp.rule6_logging", "acme-citizen-records"))
    assert res["ok"], res["error"]
    assert 'variable "argus_access_log_bucket"' not in res["patch"]
    assert "target_bucket = var.argus_access_log_bucket" in res["patch"]
    assert res["variables"] == []
    _assert_applies(tmp_path, res["patch"])


def test_logging_and_lifecycle_use_variables_not_constants(tmp_path):
    src = _write(tmp_path / "main.tf", BUCKET_HCL)
    for rule, var in (("dpdp.rule6_logging", "argus_access_log_bucket"),
                      ("dpdp.rule8_lifecycle", "argus_records_retention_days")):
        res = build_unified_patch(_finding(src, rule, "acme-citizen-records"))
        assert res["ok"], res["error"]
        assert f'+variable "{var}" {{' in res["patch"]
        assert "+  description = " in res["patch"]
        assert [v["name"] for v in res["variables"]] == [var]
        for fake in FAKE_CONSTANTS:
            assert fake not in res["patch"]
        _assert_applies(tmp_path, res["patch"])


def test_file_without_trailing_newline(tmp_path):
    src = _write(tmp_path / "main.tf", BUCKET_HCL.rstrip("\n"))
    res = build_unified_patch(_finding(src, "dpdp.rule6_versioning", "acme-citizen-records"))
    assert res["ok"], res["error"]
    assert "\\ No newline at end of file" in res["patch"]
    _assert_applies(tmp_path, res["patch"])


def test_lf_file_gives_lf_patch(tmp_path):
    src = _write(tmp_path / "main.tf", BUCKET_HCL)
    res = build_unified_patch(_finding(src, "cis.s3_public_access_block", "acme-citizen-records"))
    assert res["ok"] and "\r" not in res["patch"]
    _assert_applies(tmp_path, res["patch"])


def test_sg_variants(tmp_path):
    src = _write(tmp_path / "main.tf", '''resource "aws_security_group" "web" {
  name = "web-sg"
  ingress {
    from_port        = 443
    to_port          = 443
    protocol         = "tcp"
    cidr_blocks      = ["10.1.0.0/16", "0.0.0.0/0"] # keep the VPC range
    ipv6_cidr_blocks = ["::/0"]
  }
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_vpc_security_group_ingress_rule" "web_ssh" {
  security_group_id = aws_security_group.web.id
  cidr_ipv4         = "0.0.0.0/0"
  from_port         = 22
  ip_protocol       = "tcp"
  to_port           = 22
}
''')
    res = build_unified_patch(_finding(src, "cis.sg_open_ingress", "web-sg", resource_type="AWSIpPermissionInbound"))
    assert res["ok"], res["error"]
    p = res["patch"]
    assert 'cidr_blocks      = concat(["10.1.0.0/16"], var.argus_web_allowed_ingress_cidrs) # keep the VPC range' in p
    assert "+    ipv6_cidr_blocks = []" in p
    assert "+  cidr_ipv4         = var.argus_web_ssh_allowed_ingress_cidr" in p
    assert p.count("-    cidr_blocks") == 1  # egress untouched
    assert 'variable "argus_web_allowed_ingress_cidrs"' in p and "list(string)" in p
    _assert_applies(tmp_path, p)


def test_non_iac_and_escalated_and_unknown_rules(tmp_path):
    src = _write(tmp_path / "main.tf", BUCKET_HCL)
    live = _finding(Path("x"), "dpdp.rule6_versioning", "b")
    live["source_file"] = "aws://123456789012/ap-south-1/s3/b"
    assert build_unified_patch(live)["ok"] is False
    none_src = _finding(src, "dpdp.rule6_versioning", "b")
    none_src["source_file"] = None
    assert build_unified_patch(none_src)["ok"] is False
    missing = _finding(tmp_path / "nope.tf", "dpdp.rule6_versioning", "b")
    assert "not found" in build_unified_patch(missing)["error"]
    esc = _finding(src, "dpdp.rule6_versioning", "acme-citizen-records", escalated=True,
                   ops=[{"op": "escalate", "reason": "needs review"}])
    res = build_unified_patch(esc)
    assert res["ok"] is False and "escalated" in res["error"] and "needs review" in res["error"]
    unknown = build_unified_patch(_finding(src, "dpdp.rule15_residency", "acme-citizen-records"))
    assert unknown["ok"] is False and unknown["error"]
    weird = build_unified_patch(_finding(src, "x.unknown_rule", "acme-citizen-records"))
    assert weird["ok"] is False and "no Terraform patch generator" in weird["error"]


# --------------------------------------------------------------------------------------------------
# export_patch_file / hcl_writer
# --------------------------------------------------------------------------------------------------

def test_export_patch_file_and_hcl_writer(tmp_path):
    src = _write(tmp_path / "tf" / "main.tf", BUCKET_HCL, eol="\r\n")
    f = _finding(src, "dpdp.rule6_versioning", "acme-citizen-records", finding_id="F-TF-042")
    out = export_patch_file(f, exports_dir=tmp_path / "exports")
    assert out["ok"] and out["error"] is None
    path = Path(out["patch_path"])
    assert path.name == "F-TF-042.patch"
    assert path.read_bytes().decode("utf-8") == out["content"]
    if GIT is not None:
        assert out["applies_cleanly"] is True
        _assert_applies(src.parent, path.read_bytes().decode("utf-8"))

    legacy = export_finding_patch(f, exports_dir=tmp_path / "legacy")
    assert isinstance(legacy, Path) and "@@ -" in legacy.read_text(encoding="utf-8")

    live = dict(f, source_file="aws://123/ap-south-1/s3/b")
    assert export_patch_file(live, exports_dir=tmp_path / "exports")["ok"] is False
    note = export_finding_patch(live, exports_dir=tmp_path / "legacy")
    assert note.exists() and "No machine-applicable patch" in note.read_text(encoding="utf-8")


def test_render_hcl_diff_has_no_fake_constants():
    for rule in ("dpdp.rule6_logging", "dpdp.rule8_lifecycle", "cis.sg_open_ingress"):
        out = render_hcl_diff({"rule_id": rule, "resource_name": "b", "hcl_before": BUCKET_HCL,
                               "patch_ir": {"ops": [{"op": "set_attr", "attr": "a", "value": True}]}})
        for fake in FAKE_CONSTANTS:
            assert fake not in out["after"]


# --------------------------------------------------------------------------------------------------
# Git repositories: autocrlf, PR workflow with a bare remote
# --------------------------------------------------------------------------------------------------

def _init_repo(tmp_path: Path, autocrlf: str = "false"):
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    _git(work, "config", "user.name", "ARGUS Test")
    _git(work, "config", "user.email", "test@example.invalid")
    _git(work, "config", "core.autocrlf", autocrlf)
    _git(work, "config", "commit.gpgsign", "false")
    shutil.copytree(SAMPLE_DIR, work / "infra")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "initial")
    remote = tmp_path / "remote.git"
    subprocess.run([GIT, "init", "-q", "--bare", str(remote)], check=True, capture_output=True, timeout=60)
    _git(work, "remote", "add", "origin", str(remote))
    _git(work, "push", "-q", "origin", "main")
    return work, remote


def _bucket_finding(work: Path, fid: str = "F-TF-005", rule: str = "dpdp.rule6_versioning"):
    return _finding(work / "infra" / "main.tf", rule, "swasthya-demo-citizen-kyc-pii",
                    'resource "aws_s3_bucket" "citizen_kyc" {\n  bucket = var.bucket_name\n}', finding_id=fid)


@needs_git
@pytest.mark.parametrize("autocrlf", ["false", "true"])
def test_patch_inside_git_repo_uses_root_relative_paths(tmp_path, autocrlf):
    work, _remote = _init_repo(tmp_path, autocrlf)
    res = build_unified_patch(_bucket_finding(work))
    assert res["ok"], res["error"]
    assert res["files"] == ["infra/main.tf"]
    assert Path(res["repo_root"]).resolve() == work.resolve()
    assert "--- a/infra/main.tf" in res["patch"]
    assert res["applies_cleanly"] is True
    cp = _git_apply(work, res["patch"])
    assert cp.returncode == 0, cp.stderr.decode()


@needs_git
@pytest.mark.parametrize("autocrlf", ["false", "true"])
def test_open_pull_request_pushes_branch_and_keeps_checkout(tmp_path, monkeypatch, autocrlf):
    work, remote = _init_repo(tmp_path, autocrlf)
    monkeypatch.setattr(remediation.shutil, "which", lambda name: GIT if name == "git" else None)
    head_before = _git(work, "rev-parse", "HEAD").stdout.strip()
    tf = work / "infra" / "main.tf"
    bytes_before = tf.read_bytes()

    res = open_pull_request(_bucket_finding(work))
    assert res["ok"], res["error"]
    assert res["branch"] == "argus/fix-F-TF-005"
    assert res["pushed"] is True
    assert res["pr_url"] is None
    assert res["compare_url"] is None  # local bare remote is not GitHub
    assert "not modified" in res["message"]

    remote_sha = subprocess.run([GIT, "--git-dir", str(remote), "rev-parse", "refs/heads/argus/fix-F-TF-005"],
                                capture_output=True, text=True, check=True).stdout.strip()
    assert remote_sha == res["commit"]
    parent = _git(work, "rev-parse", f"{res['commit']}^").stdout.strip()
    assert parent == head_before
    changed = _git(work, "diff", "--name-only", head_before, res["commit"]).stdout.split()
    assert changed == ["infra/main.tf"]
    new_content = _git(work, "show", f"{res['commit']}:infra/main.tf").stdout
    assert 'resource "aws_s3_bucket_versioning" "citizen_kyc"' in new_content
    msg = _git(work, "log", "-1", "--format=%B", res["commit"]).stdout
    assert "dpdp.rule6_versioning" in msg and "F-TF-005" in msg

    # The user's checkout is untouched.
    assert _git(work, "symbolic-ref", "--short", "HEAD").stdout.strip() == "main"
    assert _git(work, "rev-parse", "HEAD").stdout.strip() == head_before
    assert _git(work, "rev-parse", "main").stdout.strip() == head_before
    assert _git(work, "status", "--porcelain").stdout == ""
    assert tf.read_bytes() == bytes_before

    # A second run does not clobber the first branch.
    again = open_pull_request(_bucket_finding(work))
    assert again["ok"] and again["branch"] == "argus/fix-F-TF-005-2"


@needs_git
@pytest.mark.parametrize("autocrlf", ["false", "true"])
def test_open_pull_request_refuses_dirty_file(tmp_path, autocrlf):
    work, remote = _init_repo(tmp_path, autocrlf)
    tf = work / "infra" / "main.tf"
    tf.write_bytes(tf.read_bytes() + b"# local edit\n")
    dirty = tf.read_bytes()
    res = open_pull_request(_bucket_finding(work))
    assert res["ok"] is False and "uncommitted" in res["error"]
    assert tf.read_bytes() == dirty
    assert _git(work, "branch", "--list", "argus/*").stdout.strip() == ""
    assert _git(work, "symbolic-ref", "--short", "HEAD").stdout.strip() == "main"


@needs_git
def test_open_pull_request_rolls_back_on_push_failure(tmp_path):
    work, _remote = _init_repo(tmp_path)
    _git(work, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    res = open_pull_request(_bucket_finding(work))
    assert res["ok"] is False and "push" in res["error"]
    assert _git(work, "branch", "--list", "argus/*").stdout.strip() == ""
    assert _git(work, "status", "--porcelain").stdout == ""
    assert _git(work, "symbolic-ref", "--short", "HEAD").stdout.strip() == "main"


@needs_git
def test_open_pull_request_without_push_and_refusals(tmp_path):
    work, _remote = _init_repo(tmp_path)
    res = open_pull_request(_bucket_finding(work), push=False)
    assert res["ok"] and res["pushed"] is False and res["compare_url"] is None
    assert _git(work, "rev-parse", "--verify", "refs/heads/argus/fix-F-TF-005").returncode == 0

    esc = dict(_bucket_finding(work), escalated=True)
    assert open_pull_request(esc)["ok"] is False
    live = dict(_bucket_finding(work), source_file="aws://1/ap-south-1/s3/b")
    assert open_pull_request(live)["ok"] is False

    outside = tmp_path / "plain"
    _write(outside / "main.tf", BUCKET_HCL)
    res = open_pull_request(_finding(outside / "main.tf", "dpdp.rule6_versioning", "acme-citizen-records"))
    assert res["ok"] is False and "not inside a git repository" in res["error"]

    _git(work, "remote", "remove", "origin")
    res = open_pull_request(_bucket_finding(work, fid="F-TF-006", rule="cis.s3_public_access_block"))
    assert res["ok"] is False and "origin" in res["error"]


def test_github_compare_url_builder():
    for url in ("https://github.com/acme/infra.git", "git@github.com:acme/infra.git",
                "ssh://git@github.com/acme/infra", "https://user:tok@github.com/acme/infra/"):
        assert github_repo_from_remote(url) == ("acme", "infra"), url
        assert github_compare_url(url, "main", "argus/fix-F-1") == \
            "https://github.com/acme/infra/compare/main...argus/fix-F-1?expand=1"
    assert github_repo_from_remote("https://gitlab.com/acme/infra.git") is None
    assert github_compare_url("C:/repos/remote.git", "main", "b") is None


# --------------------------------------------------------------------------------------------------
# aws_cli_fix
# --------------------------------------------------------------------------------------------------

def _live(rule, name, source, hcl="", **extra):
    f = {"finding_id": "F-AWS-001", "rule_id": rule, "resource_name": name, "source_file": source,
         "hcl_before": hcl, "source": "live"}
    f.update(extra)
    return f


def test_cli_fix_s3_rules_use_real_bucket():
    src = "aws://123456789012/ap-south-1/s3/acme-kyc"
    expected = {
        "cis.s3_public_access_block": "put-public-access-block --bucket acme-kyc",
        "dpdp.rule6a": "put-bucket-encryption --bucket acme-kyc",
        "dpdp.rule6_versioning": "put-bucket-versioning --bucket acme-kyc --versioning-configuration Status=Enabled",
        "dpdp.rule6_logging": "TargetBucket=<your-log-bucket>",
        "dpdp.rule8_lifecycle": "put-bucket-lifecycle-configuration --bucket acme-kyc",
    }
    for rule, needle in expected.items():
        out = aws_cli_fix(_live(rule, "acme-kyc", src))
        assert out["supported"] is True, rule
        joined = "\n".join(out["commands"])
        assert needle in joined, (rule, joined)
        assert all(c.startswith("aws ") for c in out["commands"])
        for fake in FAKE_CONSTANTS:
            assert fake not in joined
    assert "aws:kms" in "\n".join(aws_cli_fix(_live("dpdp.rule6a", "acme-kyc", src))["commands"])


def test_cli_fix_sg_rds_trail_iam():
    sg = aws_cli_fix(_live("cis.sg_open_ingress", "web-sg", "aws://123456789012/ap-south-1/ec2/sg-0abc",
                           '{"ip_range": "0.0.0.0/0", "protocol": "tcp", "fromport": 22, "toport": 22}'))
    joined = "\n".join(sg["commands"])
    assert "revoke-security-group-ingress --group-id sg-0abc" in joined
    assert "IpProtocol=tcp,FromPort=22,ToPort=22,IpRanges=[{CidrIp=0.0.0.0/0}]" in joined
    assert "<your-allowed-cidr>" in joined and "--region ap-south-1" in joined

    rds = aws_cli_fix(_live("dpdp.rule6a_rds", "citizen-db", "aws://123456789012/ap-south-1/rds/citizen-db"))
    joined = "\n".join(rds["commands"])
    assert "--db-instance-identifier citizen-db" in joined and "copy-db-snapshot" in joined
    assert "snapshot" in rds["notes"]

    acct_hcl = ('{"root_mfa_enabled": true, "guardduty_enabled": false, "cloudtrail_trails": '
                '[{"name": "org-trail", "home_region": "us-east-1", "multi_region": true, "is_logging": false}]}')
    trail = aws_cli_fix(_live("dpdp.rule7_detection", "aws-account-123456789012",
                              "aws://123456789012/ap-south-1/account", acct_hcl))
    joined = "\n".join(trail["commands"])
    assert "start-logging --name org-trail --region us-east-1" in joined
    assert "guardduty create-detector --enable --region ap-south-1" in joined

    iam = aws_cli_fix(_live("cis.iam_no_full_admin", "AdministratorAccess",
                            "aws://123456789012/iam/AdministratorAccess",
                            '{"PolicyArn": "arn:aws:iam::aws:policy/AdministratorAccess", "Role": "deployer"}'))
    assert "detach-role-policy --role-name deployer --policy-arn arn:aws:iam::aws:policy/AdministratorAccess" in \
        "\n".join(iam["commands"])


def test_cli_fix_unsupported_cases():
    iac = aws_cli_fix({"rule_id": "dpdp.rule6_versioning", "resource_name": "b", "source_file": "C:/x/main.tf"})
    assert iac["supported"] is False and iac["commands"] == []
    mfa = aws_cli_fix(_live("dpdp.rule6_account_mfa", "aws-account-1", "aws://1/ap-south-1/account"))
    assert mfa["supported"] is False and "console" in mfa["notes"]
    other = aws_cli_fix(_live("x.unknown", "n", "aws://1/ap-south-1/s3/n"))
    assert other["supported"] is False
