"""What a scan was actually able to check.

A scan that cannot read a resource must not be mistaken for a scan that found it clean.
Every scanner fills a CoverageRecorder; the result travels with the scan payload and is
stored with the workspace. Re-scan verification (backend carry-over) asks
`absence_is_evidence(coverage, finding)` before it records a fix as confirmed.

Collector states (per account / region / collector):
    complete      every read for the collector succeeded
    partial       the collector ran, but some resource-level reads failed (see `gaps`)
    unreadable    the collector could not run at all (listing denied, client unavailable)
    out_of_scope  the account or region was not part of the scan

Control evidence for one resource (used by the dashboard):
    confirmed_pass  the control was read and the policy passed
    confirmed_fail  the control was read and the policy failed (there is a finding)
    unreadable      the control could not be read; neither pass nor fail is claimed
    out_of_scope    the resource was not scanned
"""

from __future__ import annotations

import os
import re
from pathlib import PurePath, PurePosixPath, PureWindowsPath
from typing import Any, Dict, Iterable, List, Optional, Tuple

COVERAGE_VERSION = 1

COMPLETE = "complete"
PARTIAL = "partial"
UNREADABLE = "unreadable"
OUT_OF_SCOPE = "out_of_scope"
_STATE_RANK = {COMPLETE: 0, PARTIAL: 1, UNREADABLE: 2}

CONFIRMED_PASS = "confirmed_pass"
CONFIRMED_FAIL = "confirmed_fail"

GLOBAL = "global"

# Collector -> human label (shown in the dashboard coverage table).
COLLECTOR_LABELS: Dict[str, str] = {
    "s3": "S3 buckets",
    "iam": "IAM users, roles and policies",
    "account_summary": "Root account MFA",
    "cloudtrail": "CloudTrail",
    "guardduty": "GuardDuty",
    "ec2_security_groups": "EC2 security groups",
    "ec2_instances": "EC2 instances",
    "rds": "RDS instances",
    "lambda": "Lambda functions",
    "terraform_files": "Terraform files",
    "terraform_plan": "Terraform plan",
}

# Collectors that are account-wide (recorded once, region "global").
GLOBAL_COLLECTORS = frozenset({"s3", "iam", "account_summary"})

# Collectors whose resource-level gaps cannot be mapped to individual findings.
_UNPINNABLE_GAP_COLLECTORS = frozenset({"iam"})

# S3 read operation -> controls it supplies evidence for.
S3_OPERATION_CONTROLS: Dict[str, Tuple[str, ...]] = {
    "GetBucketLocation": ("residency",),
    "GetBucketEncryption": ("encryption",),
    "GetPublicAccessBlock": ("public_access",),
    "GetBucketPolicyStatus": ("public_access",),
    "GetBucketVersioning": ("versioning",),
    "GetBucketLogging": ("logging",),
    "GetBucketLifecycleConfiguration": ("retention",),
    "GetBucketTagging": ("data_classification",),
}


def control_for_rule(rule_id: str) -> Optional[str]:
    """Map a policy rule id to the control family whose evidence it needs (None = any control)."""
    r = (rule_id or "").lower()
    if "encrypt" in r or "rule6a" in r or "kms" in r:
        return "encryption"
    if "public" in r or "block_public" in r:
        return "public_access"
    if "versioning" in r:
        return "versioning"
    if "lifecycle" in r or "retention" in r or "rule8" in r:
        return "retention"
    if "rule15" in r or "region" in r or "residency" in r:
        return "residency"
    if "mfa" in r:
        return "mfa"
    if "guardduty" in r:
        return "guardduty"
    if "cloudtrail" in r or "trail" in r:
        return "cloudtrail"
    if "logging" in r or "rule7" in r:
        return "logging"
    return None


class CoverageRecorder:
    """Collects coverage while a scanner runs. Never raises from the recording methods."""

    def __init__(self, source_type: str, root: Optional[str] = None):
        self.source_type = source_type
        self.root = root
        self._collectors: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
        self._gaps: List[Dict[str, Any]] = []
        self._files: Dict[str, Dict[str, Any]] = {}
        self._accounts: List[str] = []
        self._regions: List[str] = []
        self._skipped_targets: List[Dict[str, str]] = []
        self.scope: Dict[str, Any] = {}

    # ---------------------------------------------------------------- scope
    def account(self, account_id: str) -> None:
        if account_id and account_id not in self._accounts:
            self._accounts.append(account_id)

    def regions(self, regions: Iterable[str]) -> None:
        for r in regions:
            if r and r not in self._regions:
                self._regions.append(r)

    def skipped_target(self, label: str, reason: str) -> None:
        self._skipped_targets.append({"target": str(label), "reason": str(reason)[:240]})

    # ---------------------------------------------------------------- collectors
    def collector(
        self,
        account_id: str,
        region: str,
        collector: str,
        state: str,
        detail: Optional[str] = None,
        *,
        resources: Optional[int] = None,
        evidence: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Record a collector outcome. A later call can only make the state worse, never better."""
        key = (str(account_id), str(region or GLOBAL), collector)
        rec = self._collectors.get(key)
        if rec is None:
            rec = {
                "account_id": key[0],
                "region": key[1],
                "collector": collector,
                "label": COLLECTOR_LABELS.get(collector, collector),
                "state": state,
                "detail": detail,
                "resources": resources,
            }
            self._collectors[key] = rec
        else:
            if _STATE_RANK.get(state, 0) > _STATE_RANK.get(rec["state"], 0):
                rec["state"] = state
            if detail:
                rec["detail"] = detail if not rec.get("detail") else f"{rec['detail']}; {detail}"
            if resources is not None:
                rec["resources"] = resources
        if evidence:
            rec.setdefault("evidence", {}).update(evidence)

    def gap(
        self,
        *,
        account_id: str,
        region: Optional[str],
        collector: str,
        resource_id: str,
        operation: str,
        error: str,
        controls: Optional[Iterable[str]] = None,
    ) -> None:
        """A resource-level read failed: the listed controls are unknown for that resource."""
        ctrl = list(controls) if controls is not None else list(S3_OPERATION_CONTROLS.get(operation, ()))
        self._gaps.append(
            {
                "account_id": str(account_id),
                "region": str(region or GLOBAL),
                "collector": collector,
                "resource_id": str(resource_id),
                "operation": operation,
                "error": str(error)[:160],
                "controls": ctrl,
            }
        )
        reg = GLOBAL if collector in GLOBAL_COLLECTORS else str(region or GLOBAL)
        self.collector(account_id, reg, collector, PARTIAL)

    # ---------------------------------------------------------------- IaC files
    def file(self, path: str, state: str, detail: Optional[str] = None) -> None:
        rel = _rel(path, self.root)
        self._files[rel] = {"path": rel, "state": state, "detail": detail}

    # ---------------------------------------------------------------- output
    def to_dict(self) -> Dict[str, Any]:
        collectors = sorted(self._collectors.values(), key=lambda r: (r["account_id"], r["region"], r["collector"]))
        files = sorted(self._files.values(), key=lambda r: r["path"])
        states = [c["state"] for c in collectors] + [f["state"] for f in files]
        if self._skipped_targets or any(s == UNREADABLE for s in states):
            overall = UNREADABLE if not any(s == COMPLETE for s in states) else PARTIAL
        elif any(s == PARTIAL for s in states) or self._gaps:
            overall = PARTIAL
        else:
            overall = COMPLETE
        return {
            "version": COVERAGE_VERSION,
            "source_type": self.source_type,
            "root": self.root,
            "overall": overall,
            "accounts": list(self._accounts),
            "regions": list(self._regions),
            "skipped_targets": list(self._skipped_targets),
            "collectors": collectors,
            "gaps": list(self._gaps),
            "files": files,
            "scope": dict(self.scope),
        }


# ---------------------------------------------------------------------------
# Reading coverage back
# ---------------------------------------------------------------------------

_AWS_SRC = re.compile(r"^aws://(?P<account>[^/]+)/(?P<rest>.*)$")


def _rel(path: str, root: Optional[str]) -> str:
    """Path relative to the scan root, with forward slashes and lower case on Windows-style paths."""
    p = str(path or "")
    if root:
        for flavour in (PureWindowsPath, PurePosixPath):
            try:
                return flavour(p).relative_to(flavour(root)).as_posix()
            except Exception:
                continue
    return PurePath(p).as_posix()


def finding_scope(finding: Dict[str, Any]) -> Dict[str, Any]:
    """Where a finding's evidence comes from: AWS collector + region + control, or an IaC file."""
    src = str(finding.get("source_file") or "")
    rule = str(finding.get("rule_id") or "")
    control = control_for_rule(rule)
    m = _AWS_SRC.match(src)
    if m or finding.get("source") == "live":
        account = m.group("account") if m else str(finding.get("account_id") or "")
        parts = (m.group("rest") if m else "").split("/")
        service, region = None, finding.get("region")
        if parts and parts[0] == "iam":
            service, region = "iam", GLOBAL
        elif len(parts) >= 2:
            region, service = parts[0], parts[1]
        rtype = str(finding.get("resource_type") or "")
        if service == "s3" or rtype == "AWSS3Bucket":
            collector, region = "s3", GLOBAL
        elif service == "ec2" or rtype == "AWSIpPermissionInbound":
            collector = "ec2_security_groups"
        elif service == "rds" or rtype == "AWSRDSInstance":
            collector = "rds"
        elif service == "lambda":
            collector = "lambda"
        elif service == "iam" or rtype == "AWSPolicyStatement":
            collector, region = "iam", GLOBAL
        elif service == "account" or rtype == "AWSAccount":
            if control == "mfa":
                collector, region = "account_summary", GLOBAL
            elif control == "guardduty":
                collector = "guardduty"
            else:
                collector = "cloudtrail"
        else:
            collector = service or "unknown"
        return {
            "kind": "aws",
            "account_id": account,
            "region": str(region or GLOBAL),
            "collector": collector,
            "resource_id": str(finding.get("canonical_resource_id") or finding.get("resource_id") or ""),
            "control": control,
        }
    return {"kind": "iac", "file": src, "control": control}


def absence_is_evidence(
    coverage: Optional[Dict[str, Any]],
    finding: Dict[str, Any],
    *,
    previous_root: Optional[str] = None,
) -> Tuple[bool, str]:
    """Can a re-scan with `coverage` that no longer reports `finding` be trusted as "fixed"?

    Returns (True, how) when the scan read the resource and control (or the resource is gone
    from a fully read source), else (False, why not). Missing coverage means "no".
    """
    if not coverage or not isinstance(coverage, dict):
        return False, "the re-scan did not report what it covered"
    scope = finding_scope(finding)
    if finding.get("rule_contract") and scope["kind"] == "aws":
        from local_engine import s3_contract
        receipt = ((coverage.get("scope") or {}).get("s3_public_block") or {}).get(scope["account_id"], {}).get(scope["resource_id"])
        if not receipt:
            return False, "no fresh bucket-level public access block observation"
        if (finding["rule_contract"] != receipt.get("version") or receipt.get("read") != s3_contract.READ
                or finding.get("policy_sha256") != receipt.get("policy_sha256")
                or receipt.get("policy_sha256") != s3_contract.POLICY_SHA256):
            return False, "the reviewed rule or required observation changed"
        if not receipt.get("incarnation") or receipt["incarnation"] != finding.get("resource_incarnation"):
            return False, "the bucket identity requires reconciliation"
        if not all((receipt.get("flags") or {}).get(k) is True for k in s3_contract.FLAGS):
            return False, "the required public access block flags were missing or disabled"
    if scope["kind"] == "aws":
        if coverage.get("source_type") not in (None, "aws"):
            return False, "the re-scan read a different kind of source"
        acct = scope["account_id"]
        if acct and acct not in (coverage.get("accounts") or []):
            return False, f"account {acct} was not part of the re-scan"
        region = scope["region"]
        if region != GLOBAL and region not in (coverage.get("regions") or []):
            return False, f"region {region} was not part of the re-scan"
        rec = next(
            (
                c
                for c in coverage.get("collectors") or []
                if c.get("account_id") == acct and c.get("region") == region and c.get("collector") == scope["collector"]
            ),
            None,
        )
        label = COLLECTOR_LABELS.get(scope["collector"], scope["collector"])
        if rec is None:
            return False, f"{label} in {region} was not read by the re-scan"
        if rec.get("state") not in (COMPLETE, PARTIAL):
            return False, f"{label} could not be read ({rec.get('detail') or 'read failed'})"
        if rec.get("state") == PARTIAL and scope["collector"] in _UNPINNABLE_GAP_COLLECTORS:
            # IAM findings are keyed by policy statement; a failed role-policy read cannot be pinned
            # to one statement, so any IAM gap blocks IAM verification.
            return False, f"{label} was only partly read in the re-scan"
        if rec.get("state") == PARTIAL:
            gaps = [g for g in coverage.get("gaps") or []
                    if g.get("collector") == scope["collector"] and g.get("account_id") == acct
                    and (region == GLOBAL or g.get("region") == region)]
            if not gaps:
                return False, f"{label} has an unlocalized collection gap"
            for g in gaps:
                if g.get("resource_id") and not _same_resource(g.get("resource_id"), scope["resource_id"], finding):
                    continue
                ctrl = scope["control"]
                if ctrl is None or not g.get("controls") or ctrl in g.get("controls"):
                    return False, f"{g.get('operation')} failed for this resource ({g.get('error')})"
            return True, f"{label} covered this control; collection gaps affected other evidence"
        return True, f"{label} in {region} was read in full and the finding is gone"

    # IaC
    if coverage.get("source_type") not in (None, "terraform", "tfplan"):
        return False, "the re-scan read a different kind of source"
    files = {f.get("path"): f for f in coverage.get("files") or []}
    if coverage.get("source_type") == "tfplan":
        plan = next(iter(files.values()), None)
        if plan is None or plan.get("state") != COMPLETE:
            return False, "the plan file was not read in full"
        unevaluated = (coverage.get("scope") or {}).get("unevaluated_policies") or []
        if unevaluated and scope["control"] is None:
            return False, "some policy documents in the plan are only known after apply and were not evaluated"
        return True, "the plan was read in full and the finding is gone"
    src = scope["file"]
    if not src:
        return False, "the finding has no source file"
    rel_prev = _rel(src, previous_root) if previous_root else None
    rel_new = _rel(src, coverage.get("root"))
    candidates = [c for c in (rel_prev, rel_new) if c]
    candidates_ci = {c.lower() for c in candidates}
    hit = next((f for p, f in files.items() if p in candidates or (p or "").lower() in candidates_ci), None)
    if hit is None:
        base = os.path.basename(src).lower()
        same_name = [f for p, f in files.items() if os.path.basename(p or "").lower() == base]
        if len(same_name) == 1 and not previous_root:
            hit = same_name[0]
    if hit is None:
        if any(f.get("state") == UNREADABLE for f in files.values()):
            return False, "the source file is gone and another file could not be parsed"
        return True, "the source file was removed from the configuration"
    if hit.get("state") != COMPLETE:
        return False, f"{hit.get('path')} could not be parsed ({hit.get('detail') or 'parse error'})"
    return True, f"{hit.get('path')} was parsed in full and the finding is gone"


def _same_resource(gap_rid: Any, finding_rid: str, finding: Dict[str, Any]) -> bool:
    g = str(gap_rid or "")
    if not g:
        return False
    names = {finding_rid, str(finding.get("resource_name") or "")}
    if g in names:
        return True
    # bucket ARN vs bucket name
    return any(n and (g.endswith(":::" + n) or n.endswith(":::" + g)) for n in names)


def control_evidence(coverage: Optional[Dict[str, Any]], *, account_id: str, collector: str, resource_id: str,
                     control: Optional[str], has_finding: bool, region: Optional[str] = None) -> str:
    """Evidence state of one control on one resource, for display."""
    if has_finding:
        return CONFIRMED_FAIL
    if not coverage:
        return UNREADABLE
    records = [r for r in coverage.get("collectors") or []
               if r.get("account_id") == account_id and r.get("collector") == collector
               and (region is None or collector in GLOBAL_COLLECTORS or r.get("region") == region)]
    if not records:
        return OUT_OF_SCOPE
    if len(records) != 1 or records[0].get("state") not in (COMPLETE, PARTIAL):
        return UNREADABLE
    record = records[0]
    gaps = [g for g in coverage.get("gaps") or [] if g.get("collector") == collector
            and g.get("account_id") == account_id
            and (collector in GLOBAL_COLLECTORS or g.get("region") == record.get("region"))]
    if record["state"] == PARTIAL and (not gaps or collector in _UNPINNABLE_GAP_COLLECTORS):
        return UNREADABLE
    for gap in gaps:
        if not gap.get("resource_id") or _same_resource(gap["resource_id"], resource_id, {}):
            if control is None or not gap.get("controls") or control in gap["controls"]:
                return UNREADABLE
    return CONFIRMED_PASS


def summarize(coverage: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Counts for headers and badges."""
    if not coverage:
        return {"overall": None, "complete": 0, "partial": 0, "unreadable": 0, "gaps": 0, "files_unreadable": 0}
    cols = coverage.get("collectors") or []
    return {
        "overall": coverage.get("overall"),
        "complete": sum(1 for c in cols if c.get("state") == COMPLETE),
        "partial": sum(1 for c in cols if c.get("state") == PARTIAL),
        "unreadable": sum(1 for c in cols if c.get("state") == UNREADABLE),
        "gaps": len(coverage.get("gaps") or []),
        "files_unreadable": sum(1 for f in coverage.get("files") or [] if f.get("state") != COMPLETE),
        "skipped_targets": len(coverage.get("skipped_targets") or []),
    }
