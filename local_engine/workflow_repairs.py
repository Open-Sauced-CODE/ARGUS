"""Finite Terraform repair operations and independent pre/post source verification."""

from __future__ import annotations

import difflib
import io
import ipaddress
import re
import shutil
import tarfile
import tempfile
from pathlib import Path

from local_engine.github_pr import _git, _run
from local_engine.remediation import (
    _build, _fs_lister, _fs_loader, _parse_blocks, _TfFile, _patch_text, git_apply_check,
)
from local_engine.scanners.terraform_scanner import scan_terraform_directory

OPERATIONS = {
    "cis.sg_open_ingress": "restrict_ingress",
    "dpdp.rule6_sg_open_ingress": "restrict_ingress",
    "cis.iam_no_full_admin": "remove_full_admin_statement",
    "cis.s3_default_encryption": "enable_bucket_encryption",
    "dpdp.rule6a": "enable_bucket_encryption",
    "dpdp.rule6_logging": "enable_bucket_logging",
    "dpdp.rule6_versioning": "enable_bucket_versioning",
    "dpdp.rule6a_rds": "enable_database_encryption",
}
INPUT_LABEL = {
    "restrict_ingress": "Supply the owner-approved private IPv4 CIDR for the ingress rule.",
    "remove_full_admin_statement": "Supply the exact unused, unconditional full-admin statement SID approved for removal.",
    "enable_bucket_logging": "Supply the same-module Terraform address of the approved protected log bucket.",
    "enable_database_encryption": "Confirm the database replacement review by entering replacement-review.",
}


def validate_input(operation: str, value: str) -> str:
    if operation == "restrict_ingress":
        private_ranges = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        try:
            network = ipaddress.IPv4Network(value)
        except ValueError:
            raise ValueError(INPUT_LABEL[operation]) from None
        if not any(network.subnet_of(ipaddress.IPv4Network(r)) for r in private_ranges):
            raise ValueError(INPUT_LABEL[operation])
        return str(network)
    patterns = {
        "remove_full_admin_statement": r"[a-zA-Z0-9]{1,128}",
        "enable_bucket_logging": r"aws_s3_bucket.[a-zA-Z_][a-zA-Z0-9_-]{0,127}",
        "enable_database_encryption": r"replacement-review",
    }
    if operation in patterns and not re.fullmatch(patterns[operation], value):
        raise ValueError(INPUT_LABEL[operation])
    return value if operation in patterns else ""


def _materialize(repo: Path, base_sha: str, checkout: Path) -> None:
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", base_sha):
        raise ValueError("A pinned Git commit is required")
    tree = _git(repo, "ls-tree", "-r", "-z", "--full-tree", base_sha)
    if tree.returncode:
        raise ValueError("Pinned Git tree is unavailable")
    files = []
    for entry in tree.stdout.decode("utf-8").split("\0"):
        if not entry:
            continue
        mode, name = entry.split("\t", 1)
        if not name.endswith((".tf", ".tfvars")):
            continue
        if not mode.startswith(("100644 ", "100755 ")):
            raise ValueError("Non-regular Terraform path in pinned Git tree")
        files.append(name)
    if not files or len(files) > 256:
        raise ValueError("Pinned Terraform file set is empty or exceeds the verification budget")
    archive = _git(repo, "archive", "--format=tar", base_sha, "--", *files)
    if archive.returncode or len(archive.stdout) > 8 * 1024 * 1024:
        raise ValueError("Pinned Terraform snapshot unavailable or exceeds the byte budget")
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as handle:
        for member in handle:
            if member.isdir():
                continue
            path = (checkout / member.name).resolve()
            if not member.isfile() or not path.is_relative_to(checkout):
                raise ValueError("Unsafe file in pinned Terraform snapshot")
            path.parent.mkdir(parents=True, exist_ok=True)
            with handle.extractfile(member) as data:
                path.write_bytes(data.read())


def _resource_text(text: str, address: str) -> str:
    # Reuse the renderer's HCL block boundary parser for the exact resource.
    from local_engine.remediation import _split_lines

    tf = _TfFile(Path("source.tf"), "source.tf", _split_lines(text), "\n")
    matches = [b for b in _parse_blocks(tf) if b.kind == "resource" and b.address == address]
    if len(matches) != 1:
        raise ValueError("The exact Terraform address must appear once in the finding file")
    block = matches[0]
    return "".join(line + eol for line, eol in tf.lines[block.start:block.end + 1])


def _render(before: str, snapshot: Path, file: Path, finding: dict, operation: str, value: str) -> str:
    address = str(finding.get("resource_address") or "")
    resource = _resource_text(before, address)
    if re.search(r"(?m)^\s*(?:count|for_each)\s*=", resource):
        raise ValueError("Resource instances with dynamic counts require manual review")
    if operation == "remove_full_admin_statement":
        # Require a standalone literal unconditional statement and retain all other policy bytes.
        block = re.compile(r'\{\s*Sid\s*=\s*"' + re.escape(value) +
                           r'"\s*Effect\s*=\s*"Allow"\s*Action\s*=\s*"\*"\s*Resource\s*=\s*"\*"\s*\},\s*')
        if address.split(".")[0] not in ("aws_iam_policy", "aws_iam_role_policy", "aws_iam_user_policy"):
            raise ValueError("The finding is outside the supported IAM Terraform policy types")
        after, count = block.subn("", resource)
        if count != 1 or not re.search(r'Effect\s*=\s*"Allow"', after):
            raise ValueError("Expected one approved literal full-admin statement and a remaining scoped Allow")
        return before.replace(resource, after, 1)
    if operation == "restrict_ingress":
        if not address.startswith("aws_security_group."):
            raise ValueError("This release handles inline security-group ingress")
        def replace_ingress(match: re.Match) -> str:
            return re.sub(r'(?m)^(\s*cidr_blocks\s*=\s*\[[^\]\n]*)"0\.0\.0\.0/0"(?=[^\]\n]*\])',
                          lambda item: item[1] + f'"{value}"', match[0])

        after = re.sub(r"(?ms)^\s*ingress\s*\{[^{}]+\}", replace_ingress, resource)
        return before.replace(resource, after, 1)
    if operation == "enable_bucket_logging":
        if not address.startswith("aws_s3_bucket.") or address == value:
            raise ValueError("Logging requires a distinct same-module S3 destination")
        destinations = 0
        for peer in file.parent.glob("*.tf"):
            try:
                _resource_text(peer.read_text(encoding="utf-8"), value)
            except ValueError:
                continue
            destinations += 1
        if destinations != 1:
            raise ValueError("Approved log destination is missing or ambiguous in this module")
        label = address.split(".")[1]
        return before.rstrip() + (
            f'\n\nresource "aws_s3_bucket_logging" "argus_{label}" {{\n'
            f"  bucket = {address}.id\n"
            f"  target_bucket = {value}.id\n"
            f'  target_prefix = "access/{label}/"\n}}\n'
        )
    if operation == "enable_database_encryption":
        if not address.startswith("aws_db_instance."):
            raise ValueError("Unsupported database resource type")
        after, count = re.subn(r"(?m)^(\s*storage_encrypted\s*=\s*)false(?=\s*(?:#.*)?$)", r"\g<1>true", resource)
        if count != 1:
            raise ValueError("Expected one literal unencrypted database state")
        return before.replace(resource, after, 1)

    ops = [{"op": "set_attr", "attr": "encryption_algorithm", "value": "AES256"}] if operation == "enable_bucket_encryption" else []
    workspace, changed, _ = _build(
        dict(finding, source_file=str(file), patch_ir={"ops": ops}), file, snapshot, _fs_loader, _fs_lister,
    )
    if set(changed.values()) != {file.relative_to(snapshot).as_posix()} or workspace.variables:
        raise ValueError("Edit would change a different file or introduce unresolved variables")
    patch = _patch_text(workspace, changed, lf=True)
    _apply(snapshot, patch)
    return file.read_text(encoding="utf-8")


def _apply(checkout: Path, patch: str) -> None:
    if not git_apply_check(patch, checkout)[0]:
        raise ValueError("Diff did not apply to the pinned Terraform source")
    git = shutil.which("git")
    result = _run([git, "-C", str(checkout), "apply", "-"], input_bytes=patch.encode("utf-8"))
    if result.returncode:
        raise ValueError("Could not realize the candidate diff")


def render_and_check(finding: dict, mapping: dict, operation: str, repair_input: str) -> dict:
    """Render the approved operation, then prove the source result on an isolated snapshot."""
    import hcl2

    if OPERATIONS.get(finding.get("rule_id")) != operation:
        raise ValueError("Operation does not match this finding")
    value = validate_input(operation, repair_input)
    repo, rel, sha = mapping.get("repo_root"), mapping.get("rel_path"), mapping.get("base_sha")
    if not repo or not rel or not sha or not mapping.get("tracked"):
        raise ValueError("Tracked Terraform source at a pinned commit is required")
    with tempfile.TemporaryDirectory(prefix="argus-repair-") as directory:
        checkout = Path(directory).resolve()
        file = (checkout / rel).resolve()
        if not file.is_relative_to(checkout) or not rel.endswith(".tf") or re.search(r"\s", rel):
            raise ValueError("Expected one in-scope Terraform path without whitespace")
        _materialize(Path(repo), sha, checkout)
        before = file.read_text(encoding="utf-8")
        pre = scan_terraform_directory(checkout, use_opa=True)
        if operation == "enable_bucket_logging":
            sinks = [r for r in pre["resources"] if r.get("address") == value and
                     Path(r["source_file"]).parent == file.parent]
            if len(sinks) != 1 or any(
                item.get("resource_address") == value and item.get("rule_id") in {
                    "cis.s3_public_access_block", "dpdp.rule6_public_exposure",
                    "cis.s3_default_encryption", "dpdp.rule6a",
                } for item in pre["raw_findings"]
            ):
                raise ValueError("The approved destination requires independently verified public-access block and encryption.")
        after = _render(before, checkout, file, finding, operation, value)
        hcl2.loads(after)
        patch = "".join(difflib.unified_diff(
            before.splitlines(keepends=True), after.splitlines(keepends=True),
            fromfile=f"a/{rel}", tofile=f"b/{rel}",
        ))
        file.write_bytes(before.encode("utf-8"))
        if not patch:
            raise ValueError("The candidate would make no source change")
        _apply(checkout, patch)
        post = scan_terraform_directory(checkout, use_opa=True)

        def keys(scan: dict) -> set:
            return {
                (f.get("rule_id"), f.get("resource_address"), f.get("resource_name"))
                for f in scan["raw_findings"]
            }

        before_keys, after_keys = keys(pre), keys(post)
        target = (finding.get("rule_id"), finding.get("resource_address"), finding.get("resource_name"))
        checks = {
            "pinned_source": True,
            "tracked_scope_only": True,
            "applies_cleanly": True,
            "hcl_parse_valid": True,
            "opa_used": bool(pre["opa_used"] and post["opa_used"]),
            "target_finding_cleared": target in before_keys and target not in after_keys,
            "no_new_findings": not (after_keys - before_keys),
            "scope_parse_complete": not any(
                "could not parse" in warning.lower() or "parse error" in warning.lower()
                for scan in (pre, post) for warning in scan.get("scan_warnings", [])
            ),
            "same_target_discovered": any(
                r.get("address") == target[1] and r.get("name") == target[2] for r in post["resources"]
            ),
        }
        return {"checks": checks, "raw_diff": patch, "tracked_files": [rel]}
