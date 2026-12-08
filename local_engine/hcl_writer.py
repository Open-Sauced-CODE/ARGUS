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


_VERIFY_SCRIPT = '#!/usr/bin/env python3\n"""Verify an ARGUS audit log export without ARGUS installed (Python 3 standard library only).\n\n    python verify_audit_chain.py audit_log.jsonl\n    python verify_audit_chain.py audit_log.jsonl --seq 42 --hash <64-hex head recorded earlier>\n\nEach entry\'s hash is sha256 over [prev_hash, at, kind, finding_id, actor, payload_json]. The first\ncheck proves the file is internally consistent. The --seq/--hash check compares it with a\ncheckpoint you recorded elsewhere earlier; only that detects a log rewritten from scratch.\n"""\nimport argparse\nimport hashlib\nimport json\nimport sys\n\n\ndef entry_hash(prev, at, kind, finding_id, actor, payload_json):\n    blob = json.dumps([prev, at, kind, finding_id, actor, payload_json], separators=(",", ":"))\n    return hashlib.sha256(blob.encode("utf-8")).hexdigest()\n\n\ndef main():\n    ap = argparse.ArgumentParser()\n    ap.add_argument("log")\n    ap.add_argument("--seq", type=int)\n    ap.add_argument("--hash")\n    args = ap.parse_args()\n    prev = "0" * 64\n    rows = [json.loads(line) for line in open(args.log, encoding="utf-8") if line.strip()]\n    for r in rows:\n        if r["prev_hash"] != prev or entry_hash(prev, r["at"], r["kind"], r["finding_id"], r["actor"], r["payload_json"]) != r["hash"]:\n            print(f"BROKEN at entry {r[\'seq\']}")\n            return 1\n        prev = r["hash"]\n    print(f"chain OK: {len(rows)} entries, head {prev}")\n    if args.seq is not None:\n        match = next((r for r in rows if r["seq"] == args.seq), None)\n        if match is None or match["hash"] != args.hash:\n            print(f"checkpoint MISMATCH at entry {args.seq}")\n            return 1\n        print(f"checkpoint matches entry {args.seq}")\n    return 0\n\n\nif __name__ == "__main__":\n    sys.exit(main())\n'

_AUDIT_README = 'ARGUS audit export\n==================\n\nThis bundle is technical evidence for a security or DPDP review. It is not a certification\nand does not by itself show compliance with the DPDP Act.\n\nContents\n- audit_manifest.json     what was exported, when, and from which scan\n- findings.json           open findings at export time (approved findings stay open until a re-scan confirms them)\n- compliance_dpdp.json    rule-by-rule technical check results and how each score was computed\n- privacy_receipts.json   what the privacy airlock projected and masked before any fix was drafted\n- scan_coverage.json      what the last scan could and could not read (if available)\n- audit_log.jsonl         the append-only, hash-chained log of scans, approvals and exports\n- audit_checkpoint.json   the chain head at export time\n- verify_audit_chain.py   standalone verifier (Python 3 standard library)\n- patches/                proposed Terraform patches, for review\n\nVerifying the log\n1. python verify_audit_chain.py audit_log.jsonl\n2. Record head_seq and head_hash from audit_checkpoint.json somewhere outside the exporting machine.\n3. On a later export, run: python verify_audit_chain.py audit_log.jsonl --seq <head_seq> --hash <head_hash>\n   A mismatch means entries up to that point were changed or removed.\n'


def build_audit_bundle_zip(
    *,
    scan_id: str,
    tenant: Dict[str, Any],
    findings: List[Dict[str, Any]],
    compliance: List[Dict[str, Any]],
    receipts: List[Dict[str, Any]],
    audit_rows: Optional[List[Dict[str, Any]]] = None,
    coverage: Optional[Dict[str, Any]] = None,
) -> bytes:
    """Create an in-memory audit ZIP: findings, compliance checks, receipts, patches and the audit chain.

    It is technical evidence for a review, not a certification.
    """
    buf = io.BytesIO()
    exported_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    rows = list(audit_rows or [])
    head = rows[-1] if rows else None
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        manifest = {
            "platform": "ARGUS local agent",
            "scan_id": scan_id,
            "exported_at": exported_at,
            "tenant": tenant,
            "nature": "Technical evidence for a security or DPDP review. Not a certification.",
            # What the receipts record; not a measurement of all network traffic from the machine.
            "receipts_record_no_outbound_event": all(not r.get("leaked_to_network", False) for r in receipts),
            "findings_count": len(findings),
            "receipts_count": len(receipts),
            "audit_entries": len(rows),
        }
        zf.writestr("audit_manifest.json", json.dumps(manifest, indent=2))
        zf.writestr("README.txt", _AUDIT_README)
        if coverage:
            zf.writestr("scan_coverage.json", json.dumps(coverage, indent=2, default=str))
        zf.writestr("audit_log.jsonl", "".join(json.dumps(r, default=str) + "\n" for r in rows))
        zf.writestr("audit_checkpoint.json", json.dumps({
            "head_seq": head["seq"] if head else 0,
            "head_hash": head["hash"] if head else "0" * 64,
            "entries": len(rows),
            "exported_at": exported_at,
        }, indent=2))
        zf.writestr("verify_audit_chain.py", _VERIFY_SCRIPT)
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
