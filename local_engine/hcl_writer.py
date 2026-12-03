"""Deterministic Patch-IR to Terraform HCL diff generator & DPDP Audit Exporter."""

from __future__ import annotations

import io
import json
import re
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from local_engine.paths import get_exports_dir


def render_hcl_diff(finding: Dict[str, Any]) -> Dict[str, str]:
    """Generate deterministic Terraform HCL before/after preview from Patch-IR ops."""
    before = finding.get("hcl_before") or f'# Resource: {finding.get("resource_id", "resource")}'
    patch_ir = finding.get("patch_ir") or {}
    ops = patch_ir.get("ops") or []
    rule_id = finding.get("rule_id", "")
    raw_name = str(finding.get("resource_name") or finding.get("resource_id") or "resource").split("/")[-1].split(":")[-1]
    rname = re.sub(r"[^A-Za-z0-9_-]", "_", raw_name).strip("_") or "resource"
    # Prefer a Terraform reference to the bucket resource over a quoted (possibly wrong) name.
    hdr = re.search(r'resource\s+"aws_s3_bucket"\s+"([^"]+)"', before)
    ref_m = re.search(r"aws_s3_bucket\.([A-Za-z0-9_-]+)\.(?:id|bucket)", before)
    if hdr:
        bucket_ref = f"aws_s3_bucket.{hdr.group(1)}.id"
    elif ref_m:
        bucket_ref = f"aws_s3_bucket.{ref_m.group(1)}.id"
    else:
        bucket_ref = json.dumps(raw_name)

    if not ops:
        return {"before": before, "after": "# No patch operations proposed."}

    if finding.get("escalated") or any(op.get("op") == "escalate" for op in ops):
        esc_reasons = [str(op.get("reason", "")) for op in ops if op.get("op") == "escalate" and op.get("reason")]
        reasons = "; ".join(esc_reasons) if esc_reasons else str(finding.get("reason") or "Requires architect review")
        return {
            "before": before,
            "after": (
                f"# ARGUS Escalate Router Triggered: {rule_id}\n"
                f"# {reasons}\n"
                "# Routed to Tier 3 Security Architect Review Queue (Zero unsafe mutations)."
            ),
        }

    lines: List[str] = []
    if ("encryption" in rule_id or "rule6a" in rule_id) and "rds" not in rule_id:
        lines.append(f'resource "aws_s3_bucket_server_side_encryption_configuration" "{rname}_sse" {{')
        lines.append(f"  bucket = {bucket_ref}")
        lines.append("+ rule {")
        lines.append("+   apply_server_side_encryption_by_default {")
        lines.append('+     sse_algorithm = "aws:kms"')
        lines.append("+   }")
        lines.append("+   bucket_key_enabled = true")
        lines.append("+ }")
        lines.append("}")
    elif "public" in rule_id:
        lines.append(f'resource "aws_s3_bucket_public_access_block" "{rname}_pab" {{')
        lines.append(f"  bucket = {bucket_ref}")
        for op in ops:
            attr = op.get("attr")
            val = json.dumps(op.get("value"))
            lines.append(f"+ {attr:<24} = {val}")
        lines.append("}")
    elif "versioning" in rule_id:
        lines.append(f'resource "aws_s3_bucket_versioning" "{rname}_ver" {{')
        lines.append(f"  bucket = {bucket_ref}")
        lines.append("+ versioning_configuration {")
        lines.append('+   status = "Enabled"')
        lines.append("+ }")
        lines.append("}")
    elif "logging" in rule_id and "rule7" not in rule_id:
        lines.append(f'resource "aws_s3_bucket_logging" "{rname}_log" {{')
        lines.append(f"  bucket        = {bucket_ref}")
        lines.append("+ target_bucket = var.argus_access_log_bucket # your central access-log bucket")
        lines.append(f'+ target_prefix = "s3-access-logs/{rname}/"')
        lines.append("}")
    elif "lifecycle" in rule_id or "retention" in rule_id:
        lines.append(f'resource "aws_s3_bucket_lifecycle_configuration" "{rname}_lc" {{')
        lines.append(f"  bucket = {bucket_ref}")
        lines.append("+ rule {")
        lines.append('+   id     = "argus-dpdp-retention"')
        lines.append('+   status = "Enabled"')
        lines.append("+   filter {}")
        lines.append("+   expiration { days = var.argus_retention_days } # your documented retention period")
        lines.append("+ }")
        lines.append("}")
    elif "sg_open_ingress" in rule_id:
        lines.append(f'resource "aws_security_group" "{rname}" {{')
        lines.append("- cidr_blocks = [\"0.0.0.0/0\"]")
        lines.append("+ cidr_blocks = var.argus_allowed_ingress_cidrs # your trusted office/VPN ranges")
        lines.append("}")
    elif "rds" in rule_id:
        lines.append(f'resource "aws_db_instance" "{rname}" {{')
        lines.append("- storage_encrypted = false")
        lines.append("+ storage_encrypted = true")
        lines.append("}")
    elif "rule7" in rule_id or "cloudtrail" in rule_id:
        lines.append(f'resource "aws_cloudtrail" "{rname}_trail" {{')
        lines.append("- enable_logging = false")
        lines.append("+ enable_logging = true")
        lines.append("+ enable_log_file_validation = true")
        lines.append("}")
    else:
        lines.append(f"# Verified Patch-IR for {rname} ({rule_id})")
        for op in ops:
            lines.append(f"+ {op.get('op')}: {op.get('attr', '')} = {json.dumps(op.get('value'))}")

    return {"before": before, "after": "\n".join(lines)}


def export_finding_patch(finding: Dict[str, Any], exports_dir: Optional[Path] = None) -> Path:
    """Write ``<exports>/<finding_id>.patch`` and return its path.

    IaC findings get a real unified diff from :func:`local_engine.remediation.export_patch_file`
    (``git apply`` accepts it). Findings without an applicable patch (live/sample findings, escalated
    findings, unsupported rules) get a commented note explaining why, never a fake diff.
    """
    from local_engine.remediation import export_patch_file

    out_dir = Path(exports_dir or get_exports_dir())
    out_dir.mkdir(parents=True, exist_ok=True)
    exported = export_patch_file(finding, exports_dir=out_dir)
    if exported.get("ok") and exported.get("patch_path"):
        return Path(exported["patch_path"])

    fid = finding.get("finding_id", "finding")
    safe_fid = re.sub(r"[^A-Za-z0-9._-]", "-", str(fid)).strip(".-") or "finding"
    patch_path = out_dir / f"{safe_fid}.patch"
    reason = str(exported.get("error") or "no applicable patch")
    note_lines = [
        f"# ARGUS remediation note ({fid})",
        f"# Rule: {finding.get('rule_id')}",
        f"# Resource: {finding.get('resource_name') or finding.get('resource_id')}",
        f"# Generated: {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}",
        "#",
        "# No machine-applicable patch was produced:",
        *[f"#   {part}" for part in reason.splitlines() or [reason]],
    ]
    patch_path.write_text("\n".join(note_lines) + "\n", encoding="utf-8")
    return patch_path


def build_audit_bundle_zip(
    *,
    scan_id: str,
    tenant: Dict[str, Any],
    findings: List[Dict[str, Any]],
    compliance: List[Dict[str, Any]],
    receipts: List[Dict[str, Any]],
) -> bytes:
    """Create an in-memory DPDP Compliance Audit ZIP containing receipts, findings, and diffs."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        manifest = {
            "platform": "ARGUS Local Zero-Egress Engine",
            "scan_id": scan_id,
            "exported_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "tenant": tenant,
            "zero_data_egress_verified": all(not r.get("leaked_to_network", False) for r in receipts),
            "findings_count": len(findings),
            "receipts_count": len(receipts),
        }
        zf.writestr("audit_manifest.json", json.dumps(manifest, indent=2))
        zf.writestr("findings.json", json.dumps(findings, indent=2))
        zf.writestr("compliance_dpdp.json", json.dumps(compliance, indent=2))
        zf.writestr("privacy_receipts.json", json.dumps(receipts, indent=2))
        for f in findings:
            real_patch = None
            try:
                from local_engine.remediation import build_unified_patch

                built = build_unified_patch(f, verify=False)
                if built.get("ok"):
                    real_patch = built["patch"]
            except Exception:
                real_patch = None
            if real_patch:
                zf.writestr(f"patches/{f.get('finding_id', 'patch')}.patch", real_patch)
                continue
            diff = f.get("diff")
            if diff and diff.get("after"):
                zf.writestr(f"patches/{f.get('finding_id', 'patch')}.preview.txt", diff["after"])
    return buf.getvalue()
