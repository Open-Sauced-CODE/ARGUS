"""Read-only AWS control-plane scanner enforcing privacy.iam_guard BEFORE any resource read."""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import unquote

from local_engine.coverage import COMPLETE, GLOBAL, UNREADABLE, CoverageRecorder
from local_engine.graph.inmemory_session import LocalCartographySession
from local_engine.paths import find_opa_binary, get_policy_dir  # noqa: F401  (kept for callers/tests)
from local_engine.scanners.terraform_scanner import (  # noqa: F401  (_fallback_eval kept for callers)
    PERSONAL_DATA_CLASSES,
    is_crown_jewel_tagged,
    _fallback_eval,
    data_class_from_tags,
    evaluate_rego_items,
    make_resource_row,
    normalize_tags,
)

from local_engine import s3_contract
from privacy.iam_guard import (
    fetch_identity_policy_documents,
    find_forbidden_permissions,
    find_watchlist_permissions,
)

try:
    from ml.real_data.rego_runner import evaluate as opa_evaluate

    REGO_RUNNER_AVAILABLE = True
except Exception:
    opa_evaluate = None
    REGO_RUNNER_AVAILABLE = False


def _iter(client: Any, operation: str, key: str, **kwargs: Any):
    """Yield every item of `key` across all pages of a list/describe call.

    Real accounts routinely exceed one page (IAM returns 100 roles per page by default), so
    unpaginated calls silently miss resources. Falls back to a single call when the
    operation has no paginator.
    """
    try:
        can_page = client.can_paginate(operation) is True
    except AttributeError:
        can_page = False
    if can_page:
        for page in client.get_paginator(operation).paginate(**kwargs):
            for item in page.get(key, []) or []:
                yield item
    else:
        page = getattr(client, operation)(**kwargs)
        if page.get("NextToken") or page.get("ContinuationToken") or page.get("IsTruncated"):
            raise RuntimeError(f"{operation} returned an incomplete page without paginator support")
        yield from page.get(key, []) or []


def _client_config():
    try:
        from botocore.config import Config  # type: ignore

        return Config(retries={"mode": "adaptive", "max_attempts": 8}, user_agent_extra="argus-local-audit")
    except Exception:
        return None


def _account_mfa_enabled(iam: Any) -> Optional[bool]:
    """Root-account MFA from iam:GetAccountSummary (included in SecurityAudit). None if unreadable."""
    try:
        summary = iam.get_account_summary().get("SummaryMap", {})
    except Exception:
        return None
    if "AccountMFAEnabled" not in summary:
        return None
    return int(summary.get("AccountMFAEnabled", 0)) == 1


def _cloudtrail_logging(
    aws_session: Any, ct: Any, region: str, config: Any
) -> Tuple[Optional[bool], List[Dict[str, Any]]]:
    """True if at least one trail visible from `region` is actively logging (GetTrailStatus.IsLogging).

    A trail that exists but is stopped does not count. None means the status could not be read.
    """
    try:
        trails = ct.describe_trails(includeShadowTrails=True).get("trailList", [])
    except Exception:
        return None, []
    summary: List[Dict[str, Any]] = []
    any_logging = False
    unknown = False
    for t in trails:
        name = t.get("TrailARN") or t.get("Name")
        home = t.get("HomeRegion") or region
        client = ct
        if home != region:
            try:
                client = aws_session.client("cloudtrail", region_name=home, **({"config": config} if config else {}))
            except Exception:
                client = ct
        is_logging: Optional[bool]
        try:
            is_logging = bool(client.get_trail_status(Name=name).get("IsLogging", False))
        except Exception:
            is_logging = None
            unknown = True
        summary.append(
            {
                "name": t.get("Name"),
                "home_region": home,
                "multi_region": bool(t.get("IsMultiRegionTrail", False)),
                "is_logging": is_logging,
            }
        )
        any_logging = any_logging or bool(is_logging)
    if any_logging:
        return True, summary
    if unknown:
        return None, summary
    return False, summary


def _guardduty_enabled(gd: Any) -> Optional[bool]:
    """True if a GuardDuty detector in this region is ENABLED. None if unreadable."""
    if gd is None:
        return None
    try:
        detector_ids = list(_iter(gd, "list_detectors", "DetectorIds"))
    except Exception:
        return None
    if not detector_ids:
        return False
    for did in detector_ids:
        try:
            if str(gd.get_detector(DetectorId=did).get("Status", "")).upper() == "ENABLED":
                return True
        except Exception:
            return None
    return False


class IamGuardBlockedError(PermissionError):
    """Raised when the AWS scanner identity possesses forbidden data-plane permissions."""

    def __init__(self, message: str, forbidden: List[str], identity: str = ""):
        super().__init__(message)
        self.forbidden = forbidden
        self.identity = identity


def _build_boto_session(
    *,
    profile: Optional[str] = None,
    role_arn: Optional[str] = None,
    external_id: Optional[str] = None,
    region: str = "ap-south-1",
    boto3_module: Any = None,
):
    if boto3_module is None:
        import boto3 as boto3_module  # type: ignore

    base_session = (
        boto3_module.Session(profile_name=profile, region_name=region)
        if profile
        else boto3_module.Session(region_name=region)
    )
    if role_arn:
        sts = base_session.client("sts", region_name=region)
        assume_kwargs: Dict[str, Any] = {
            "RoleArn": role_arn,
            "RoleSessionName": "argus-local-audit",
        }
        if external_id:
            assume_kwargs["ExternalId"] = external_id
        creds = sts.assume_role(**assume_kwargs)["Credentials"]
        return boto3_module.Session(
            aws_access_key_id=creds["AccessKeyId"],
            aws_secret_access_key=creds["SecretAccessKey"],
            aws_session_token=creds["SessionToken"],
            region_name=region,
        )
    return base_session


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

ProgressFn = Callable[[str, float, Dict[str, Any]], None]
_WORLD = ("0.0.0.0/0", "::/0")

# Reachability evidence labels. ARGUS reads configuration; it does not send traffic.
REACH_CONFIG = "configuration_observed"      # a setting that can expose the resource was seen
REACH_POTENTIAL = "potentially_reachable"    # several settings line up (e.g. public IP + open security group)
REACH_CONFIRMED = "reachability_confirmed"   # an external analysis (e.g. VPC Reachability Analyzer) confirmed a path
_ICMP = ("icmp", "icmpv6", "1", "58")


def _error_code(exc: BaseException) -> str:
    resp = getattr(exc, "response", None)
    if isinstance(resp, dict):
        return str((resp.get("Error") or {}).get("Code") or "")
    return ""


def _short_error(exc: BaseException) -> str:
    code = _error_code(exc)
    msg = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
    if code and code not in msg:
        msg = f"{code}: {msg}"
    return msg[:240]


def _emit(on_progress: Optional[ProgressFn], stage: str, progress: float, counts: Dict[str, Any]) -> None:
    if on_progress is None:
        return
    try:
        on_progress(stage, max(0.0, min(1.0, float(progress))), dict(counts))
    except Exception:
        pass  # a broken progress callback must never fail the scan


def _dedupe(seq: List[str]) -> List[str]:
    out: List[str] = []
    for s in seq:
        if s and s not in out:
            out.append(s)
    return out


def _list_or_empty(val: Any) -> List[Any]:
    if val is None:
        return []
    return list(val) if isinstance(val, list) else [val]


class _Acc:
    """Rows collected for one account (merged across accounts at the end)."""

    def __init__(self, account_id: str, label: str, warn: Callable[[str], None], cov: Optional[CoverageRecorder] = None):
        self.account_id = account_id
        self.label = label
        self.warn = warn
        self.cov = cov if cov is not None else CoverageRecorder("aws")
        self.account_bpa: Optional[Dict[str, bool]] = None  # account-level S3 Block Public Access (None = unknown)
        self.eval_items: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
        self.principals: List[Dict[str, Any]] = []
        self.keys: List[Dict[str, Any]] = []
        self.trusts: List[Dict[str, Any]] = []
        self.buckets: List[Dict[str, Any]] = []
        self.statements: List[Dict[str, Any]] = []
        self.net_rules: List[Dict[str, Any]] = []
        self.sg_vpcs: List[Dict[str, Any]] = []
        self.resources: List[Dict[str, Any]] = []
        self.profile_roles: Dict[str, List[str]] = {}

    def item(self, rego_res: Dict[str, Any], *, rid: str, name: str, source_file: str, hcl_before: str, region: Optional[str]) -> None:
        self.eval_items.append(
            (
                rego_res,
                {
                    "id": rid,
                    "name": name,
                    "source_file": source_file,
                    "hcl_before": hcl_before,
                    "account_id": self.account_id,
                    "region": region,
                },
            )
        )

    def row(self, **kw: Any) -> None:
        self.resources.append(make_resource_row(source="live", account_id=self.account_id, **kw))


# ---------------------------------------------------------------------------
# Global services (once per account): S3, IAM
# ---------------------------------------------------------------------------


_S3_ABSENT_CODES = {
    "GetBucketEncryption": ("ServerSideEncryptionConfigurationNotFoundError",),
    "GetPublicAccessBlock": ("NoSuchPublicAccessBlockConfiguration",),
    "GetBucketLifecycleConfiguration": ("NoSuchLifecycleConfiguration",),
    "GetBucketTagging": ("NoSuchTagSet",),
    "GetBucketPolicyStatus": ("NoSuchBucketPolicy",),
}


def _account_public_access_block(acc: _Acc, s3control: Any) -> None:
    """Account-level S3 Block Public Access. Evidence only: unknown when unreadable, never a warning."""
    if s3control is None:
        return
    try:
        cfg = s3control.get_public_access_block(AccountId=acc.account_id)["PublicAccessBlockConfiguration"]
        acc.account_bpa = {
            "block_public_acls": bool(cfg.get("BlockPublicAcls", False)),
            "block_public_policy": bool(cfg.get("BlockPublicPolicy", False)),
            "ignore_public_acls": bool(cfg.get("IgnorePublicAcls", False)),
            "restrict_public_buckets": bool(cfg.get("RestrictPublicBuckets", False)),
        }
    except Exception as exc:
        if _error_code(exc) == "NoSuchPublicAccessBlockConfiguration":
            acc.account_bpa = {
                "block_public_acls": False,
                "block_public_policy": False,
                "ignore_public_acls": False,
                "restrict_public_buckets": False,
            }
        else:
            acc.account_bpa = None
    acc.cov.collector(
        acc.account_id,
        GLOBAL,
        "s3",
        COMPLETE,
        evidence={"account_block_public_access": acc.account_bpa},
    )


def _effective_s3_exposure(
    bucket_bpa: Optional[Dict[str, bool]], account_bpa: Optional[Dict[str, bool]], policy_public: Optional[bool]
) -> Tuple[str, str]:
    """Effective public exposure of a bucket, kept separate from its configured controls.

    Returns (state, explanation). States: public, not_public, blocked, unknown.
    `policy_public` is GetBucketPolicyStatus.IsPublic (AWS's own evaluation of the bucket policy).
    ACL-based exposure and access points are not evaluated here; the explanation says so.
    """
    restrict = any(b and b.get("restrict_public_buckets") for b in (bucket_bpa, account_bpa))
    if restrict:
        where = "account" if account_bpa and account_bpa.get("restrict_public_buckets") else "bucket"
        return "blocked", f"RestrictPublicBuckets is on at the {where} level, so public policies are not honoured."
    if policy_public is True and (bucket_bpa is None or account_bpa is None):
        return "unknown", "AWS reports a public policy, but effective Block Public Access could not be established."
    if policy_public is True:
        return "public", "AWS reports the bucket policy as public and no Block Public Access setting restricts it."
    if policy_public is False:
        note = "" if account_bpa is not None else " Account-level Block Public Access could not be read."
        return "not_public", "AWS reports the bucket policy as not public (ACLs and access points not evaluated)." + note
    return "unknown", "The bucket policy status could not be read."


def _scan_s3(acc: _Acc, s3: Any, home_region: str, approved: List[str],
             scan_regions: Optional[List[str]] = None) -> None:
    """Buckets and their controls. A setting that cannot be read is recorded as unknown (a coverage
    gap) instead of defaulting to a failing value, so it raises neither a finding nor a false pass."""
    account_id = acc.account_id
    try:
        bucket_list = list(_iter(s3, "list_buckets", "Buckets"))
    except Exception as exc:
        acc.warn(f"S3 bucket listing failed ({_short_error(exc)}); buckets were not scanned.")
        acc.cov.collector(account_id, GLOBAL, "s3", UNREADABLE, f"ListBuckets: {_short_error(exc)}")
        return
    read_errors: Dict[str, int] = {}

    def _read(op: str, barn: str, fn: Callable[[], Any]) -> Tuple[bool, Any]:
        """(ok, value). ok=False with value None means 'absent' (a known state); raises nothing."""
        try:
            return True, fn()
        except Exception as exc:
            code = _error_code(exc)
            if code in _S3_ABSENT_CODES.get(op, ()):
                return False, None
            key = f"{op} ({code or type(exc).__name__})"
            read_errors[key] = read_errors.get(key, 0) + 1
            acc.cov.gap(
                account_id=account_id,
                region=GLOBAL,
                collector="s3",
                resource_id=barn,
                operation=op,
                error=code or type(exc).__name__,
            )
            raise _Unreadable() from exc

    for b in bucket_list:
        bname = b["Name"]
        barn = f"arn:aws:s3:::{bname}"
        unknown: List[str] = []

        b_region: Optional[str] = home_region
        try:
            ok, loc = _read("GetBucketLocation", barn, lambda: s3.get_bucket_location(Bucket=bname).get("LocationConstraint"))
            b_region = ("eu-west-1" if loc == "EU" else loc or "us-east-1") if ok else None
        except _Unreadable:
            b_region = None
            unknown.append("residency")

        if scan_regions and b_region not in scan_regions:
            reason = "location unreadable" if b_region is None else "region outside requested scope"
            acc.cov.gap(account_id=account_id, region=GLOBAL, collector="s3", resource_id=barn,
                        operation="BucketScope", error=reason, controls=[])
            continue

        enc_enabled: Optional[bool] = False
        enc_alg = "none"
        try:
            ok, rules = _read(
                "GetBucketEncryption",
                barn,
                lambda: s3.get_bucket_encryption(Bucket=bname)["ServerSideEncryptionConfiguration"]["Rules"],
            )
            if ok and rules:
                enc_enabled = True
                enc_alg = rules[0].get("ApplyServerSideEncryptionByDefault", {}).get("SSEAlgorithm", "AES256")
        except _Unreadable:
            enc_enabled, enc_alg = None, "unknown"
            unknown.append("encryption")

        pab: Optional[Dict[str, bool]] = {
            "block_public_acls": False,
            "block_public_policy": False,
            "ignore_public_acls": False,
            "restrict_public_buckets": False,
        }
        try:
            ok, pab_cfg = _read(
                "GetPublicAccessBlock", barn, lambda: s3.get_public_access_block(Bucket=bname)["PublicAccessBlockConfiguration"]
            )
            if ok:
                pab = {
                    "block_public_acls": bool(pab_cfg.get("BlockPublicAcls", False)),
                    "block_public_policy": bool(pab_cfg.get("BlockPublicPolicy", False)),
                    "ignore_public_acls": bool(pab_cfg.get("IgnorePublicAcls", False)),
                    "restrict_public_buckets": bool(pab_cfg.get("RestrictPublicBuckets", False)),
                }
        except _Unreadable:
            pab = None
            unknown.append("public_access")

        ver_status: Optional[str] = "Suspended"
        try:
            ok, ver = _read("GetBucketVersioning", barn, lambda: s3.get_bucket_versioning(Bucket=bname).get("Status"))
            ver_status = (ver or "Suspended") if ok else "Suspended"
        except _Unreadable:
            ver_status = None
            unknown.append("versioning")

        logging_enabled: Optional[bool] = False
        try:
            ok, log_cfg = _read("GetBucketLogging", barn, lambda: s3.get_bucket_logging(Bucket=bname).get("LoggingEnabled"))
            logging_enabled = bool(log_cfg) if ok else False
        except _Unreadable:
            logging_enabled = None
            unknown.append("logging")

        # DPDP Rule 8 signal: an enabled lifecycle rule that actually expires objects.
        has_lifecycle: Optional[bool] = False
        lifecycle_rules: List[Dict[str, Any]] = []
        try:
            ok, lc = _read(
                "GetBucketLifecycleConfiguration",
                barn,
                lambda: list(s3.get_bucket_lifecycle_configuration(Bucket=bname).get("Rules", []) or []),
            )
            if ok:
                lifecycle_rules = lc
                has_lifecycle = any(
                    r.get("Status") == "Enabled"
                    and isinstance(r.get("Expiration"), dict)
                    and (r["Expiration"].get("Days") or r["Expiration"].get("Date"))
                    for r in lifecycle_rules
                    if isinstance(r, dict)
                )
        except _Unreadable:
            has_lifecycle = None
            unknown.append("retention")

        tags: Dict[str, str] = {}
        try:
            ok, tagset = _read("GetBucketTagging", barn, lambda: s3.get_bucket_tagging(Bucket=bname).get("TagSet", []))
            if ok:
                tags = normalize_tags(tagset)
        except _Unreadable:
            unknown.append("data_classification")

        # Effective exposure (reported, not used by the Rego rules): AWS's own policy evaluation.
        policy_public: Optional[bool] = None
        try:
            ps = s3.get_bucket_policy_status(Bucket=bname)
            value = (ps.get("PolicyStatus") or {}).get("IsPublic")
            policy_public = value if isinstance(value, bool) else None
        except Exception as exc:
            policy_public = False if _error_code(exc) == "NoSuchBucketPolicy" else None
        exposure, exposure_note = _effective_s3_exposure(pab, acc.account_bpa, policy_public)

        data_class = data_class_from_tags(tags)
        personal_data = (
            any(k in bname.lower() for k in ("pii", "kyc", "patient", "health", "citizen", "customer"))
            or str(tags.get("contains_personal_data", "")).lower() == "true"
            or data_class in PERSONAL_DATA_CLASSES
        )

        # Rego input: an unknown control is given its passing value so no finding is asserted on a guess.
        # The coverage gap (and the "unknown" entries in the displayed evidence) carry the uncertainty.
        rego_res = {
            "resource_type": "AWSS3Bucket",
            "name": bname,
            "arn": barn,
            "region": b_region if b_region is not None else (approved[0] if approved else home_region),
            "approved_regions": approved,
            "personal_data": personal_data,
            "default_encryption": True if enc_enabled is None else enc_enabled,
            "encryption_algorithm": "unknown" if enc_enabled is None else enc_alg,
            **(pab if pab is not None else {k: True for k in (
                "block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets")}),
            "versioning_status": "Enabled" if ver_status is None else ver_status,
            "logging_enabled": True if logging_enabled is None else logging_enabled,
            "has_lifecycle_expiration": True if has_lifecycle is None else bool(has_lifecycle),
        }
        if has_lifecycle is None:
            rego_res["_lifecycle_unknown"] = True
        if unknown:
            rego_res["_unknown_controls"] = list(unknown)
        shown: Dict[str, Any] = {
            "name": bname,
            "arn": barn,
            "region": b_region,
            "personal_data": personal_data,
            "configured_controls": {
                "default_encryption": enc_enabled,
                "encryption_algorithm": enc_alg if enc_enabled is not None else None,
                "bucket_public_access_block": pab,
                "versioning_status": ver_status,
                "logging_enabled": logging_enabled,
                "has_lifecycle_expiration": has_lifecycle,
            },
            "effective_exposure": {
                "state": exposure,
                "explanation": exposure_note,
                "account_public_access_block": acc.account_bpa,
                "policy_is_public": policy_public,
            },
            "unreadable_controls": list(unknown),
        }
        acc.item(
            rego_res,
            rid=barn,
            name=bname,
            source_file=f"aws://{account_id}/{b_region or 'unknown'}/s3/{bname}",
            hcl_before=json.dumps(shown, indent=2),
            region=b_region,
        )
        creation = b.get("CreationDate")
        incarnation = creation.isoformat() if hasattr(creation, "isoformat") else None
        acc.eval_items[-1][1]["resource_incarnation"] = incarnation
        checks = acc.cov.scope.setdefault("s3_public_block", {}).setdefault(account_id, {})
        checks[barn] = {"flags": pab, "incarnation": incarnation, "version": s3_contract.VERSION,
                        "read": s3_contract.READ, "policy_sha256": s3_contract.POLICY_SHA256}
        acc.buckets.append({"id": barn, "name": bname, "props": {"contains_personal_data": personal_data}})
        acc.row(
            resource_id=barn,
            name=bname,
            rtype="aws_s3_bucket",
            region=b_region,
            tags={**({"DataClassification": data_class} if data_class in {
                "public", "internal", "personal", "pii", "sensitive", "confidential", "restricted"
            } else {}), **({"argus:crown-jewel": "true"} if is_crown_jewel_tagged(tags) else {})},
            node_id=barn,
            details={
                "creation_time": incarnation,
                "bucket_public_access_block": pab,
                "account_public_access_block": acc.account_bpa,
                "policy_is_public": policy_public,
                "encryption_algorithm": enc_alg if enc_enabled is not None else None,
                "logging_enabled": logging_enabled,
                "lifecycle_expiration": has_lifecycle,
                "lifecycle_rules": len(lifecycle_rules),
                "effective_exposure": exposure,
                "effective_exposure_note": exposure_note,
                "unreadable_controls": list(unknown),
            },
        )

    acc.cov.collector(account_id, GLOBAL, "s3", COMPLETE, resources=len(bucket_list))
    if read_errors:
        detail = ", ".join(f"{k} x{v}" for k, v in sorted(read_errors.items()))
        acc.warn(
            f"Some S3 bucket settings could not be read ({detail}); those controls are reported as unknown "
            "and a re-scan cannot confirm fixes that depend on them."
        )


class _Unreadable(Exception):
    """Internal marker: a control read failed (already recorded as a coverage gap)."""


def _decode_policy(doc: Any) -> Any:
    """IAM returns policy documents URL-encoded JSON on the wire; boto3 usually decodes them."""
    if isinstance(doc, str):
        try:
            return json.loads(unquote(doc))
        except Exception:
            return {}
    return doc


def _policy_statements(doc: Any) -> List[Dict[str, Any]]:
    doc = _decode_policy(doc)
    raw = doc.get("Statement", []) if isinstance(doc, dict) else []
    if isinstance(raw, dict):
        raw = [raw]
    return [s for s in raw if isinstance(s, dict)]


def _add_statement(acc: _Acc, *, pid: str, pol_arn: str, pol_name: str, sidx: int, stmt: Dict[str, Any], source_file: str) -> None:
    acts = _list_or_empty(stmt.get("Action"))
    ress = _list_or_empty(stmt.get("Resource"))
    stmt_id = f"{pol_arn}#stmt{sidx}"
    acc.statements.append(
        {
            "pid": pid,
            "polid": pol_arn,
            "polname": pol_name,
            "stmt_id": stmt_id,
            "stmt_sid": stmt.get("Sid") or f"stmt{sidx}",
            "effect": stmt.get("Effect", "Allow"),
            "action": acts,
            "resource": ress,
        }
    )
    acc.item(
        {"resource_type": "AWSPolicyStatement", "effect": stmt.get("Effect", "Allow"), "action": acts, "resource": ress},
        rid=stmt_id,
        name=pol_name,
        source_file=source_file,
        hcl_before=json.dumps(stmt, indent=2, default=str),
        region=None,
    )


def _scan_iam(acc: _Acc, iam: Any) -> None:
    _scan_users(acc, iam)
    _scan_roles(acc, iam)
    acc.cov.collector(acc.account_id, GLOBAL, "iam", COMPLETE)

    # Instance profiles -> roles (lets EC2 instances resolve to the role they run as)
    try:
        for prof in _iter(iam, "list_instance_profiles", "InstanceProfiles"):
            parn = prof.get("Arn")
            if parn:
                acc.profile_roles[parn] = [r.get("Arn") for r in prof.get("Roles", []) or [] if r.get("Arn")]
    except Exception as exc:
        acc.warn(f"IAM instance profile listing failed ({_short_error(exc)}); EC2 instance roles could not be resolved.")
        acc.cov.collector(acc.account_id, GLOBAL, "iam", "partial", f"ListInstanceProfiles: {_short_error(exc)}")


def _scan_users(acc: _Acc, iam: Any) -> None:
    """Users are iterated lazily so each page is followed by its users' access-key calls."""
    key_failures = 0
    try:
        for u in _iter(iam, "list_users", "Users"):
            key_failures += _scan_one_user(acc, iam, u)
    except Exception as exc:
        acc.warn(f"IAM user listing failed ({_short_error(exc)}); users and access keys may be incomplete.")
        acc.cov.collector(acc.account_id, GLOBAL, "iam", UNREADABLE, f"ListUsers: {_short_error(exc)}")
    if key_failures:
        acc.warn(f"Access keys could not be listed for {key_failures} IAM user(s).")


def _scan_one_user(acc: _Acc, iam: Any, u: Dict[str, Any]) -> int:
    uarn = u["Arn"]
    uname = u["UserName"]
    acc.principals.append({"id": uarn, "name": uname, "labels": ["AWSPrincipal", "AWSUser"]})
    acc.row(resource_id=uarn, name=uname, rtype="aws_iam_user", region=None, tags=normalize_tags(u.get("Tags")), node_id=uarn)
    try:
        for k in _iter(iam, "list_access_keys", "AccessKeyMetadata", UserName=uname):
            status = k.get("Status", "Active")
            acc.keys.append({"uid": uarn, "kid": k["AccessKeyId"], "status": status})
            acc.row(
                resource_id=k["AccessKeyId"],
                name=f"{uname} access key ****{str(k['AccessKeyId'])[-4:]}",
                rtype="aws_iam_access_key",
                region=None,
                node_id=f"KEY:{k['AccessKeyId']}" if str(status).lower() == "active" else None,
                details={"status": status, "user": uname},
            )
    except Exception as exc:
        acc.cov.gap(account_id=acc.account_id, region=GLOBAL, collector="iam", resource_id=uarn,
                    operation="ListAccessKeys", error=_error_code(exc) or type(exc).__name__, controls=[])
        return 1
    return 0


def _scan_roles(acc: _Acc, iam: Any) -> None:
    """Roles, trust, attached and inline policies (lazy iteration, like users)."""
    policy_failures = 0
    try:
        for role in _iter(iam, "list_roles", "Roles"):
            policy_failures += _scan_one_role(acc, iam, role)
    except Exception as exc:
        acc.warn(f"IAM role listing failed ({_short_error(exc)}); roles and their policies may be incomplete.")
        acc.cov.collector(acc.account_id, GLOBAL, "iam", UNREADABLE, f"ListRoles: {_short_error(exc)}")
    if policy_failures:
        acc.warn(f"Policies could not be read for {policy_failures} IAM role policy listing(s); their permissions are missing from the graph.")


def _scan_one_role(acc: _Acc, iam: Any, role: Dict[str, Any]) -> int:
    account_id = acc.account_id
    policy_failures = 0
    rarn = role["Arn"]
    rname = role["RoleName"]
    acc.principals.append({"id": rarn, "name": rname, "labels": ["AWSPrincipal", "AWSRole"]})
    acc.row(resource_id=rarn, name=rname, rtype="aws_iam_role", region=None, tags=normalize_tags(role.get("Tags")), node_id=rarn)
    assume_doc = role.get("AssumeRolePolicyDocument") or {}
    for stmt in _policy_statements(assume_doc):
        princ = stmt.get("Principal", {})
        if isinstance(princ, dict) and "AWS" in princ:
            for p in _list_or_empty(princ["AWS"]):
                acc.trusts.append({"rid": rarn, "pid": str(p)})
    try:
        for ap in _iter(iam, "list_attached_role_policies", "AttachedPolicies", RoleName=rname):
            pol_arn = ap["PolicyArn"]
            if pol_arn.startswith("arn:aws:iam::aws:policy/"):
                if pol_arn.endswith("/AdministratorAccess"):
                    stmt_id = f"{pol_arn}#stmt0"
                    acc.statements.append(
                        {
                            "pid": rarn,
                            "polid": pol_arn,
                            "polname": ap.get("PolicyName", "AdministratorAccess"),
                            "stmt_id": stmt_id,
                            "stmt_sid": "AdminManaged",
                            "effect": "Allow",
                            "action": ["*"],
                            "resource": ["*"],
                        }
                    )
                    acc.item(
                        {"resource_type": "AWSPolicyStatement", "effect": "Allow", "action": ["*"], "resource": ["*"]},
                        rid=stmt_id,
                        name=ap.get("PolicyName", "AdministratorAccess"),
                        source_file=f"aws://{account_id}/iam/AdministratorAccess",
                        hcl_before=json.dumps({"PolicyArn": pol_arn, "Role": rname}, indent=2),
                        region=None,
                    )
                continue
            ver = iam.get_policy(PolicyArn=pol_arn)["Policy"]["DefaultVersionId"]
            doc = iam.get_policy_version(PolicyArn=pol_arn, VersionId=ver)["PolicyVersion"]["Document"]
            for sidx, stmt in enumerate(_policy_statements(doc)):
                _add_statement(
                    acc, pid=rarn, pol_arn=pol_arn, pol_name=ap["PolicyName"], sidx=sidx, stmt=stmt,
                    source_file=f"aws://{account_id}/iam/{ap['PolicyName']}",
                )
    except Exception as exc:
        policy_failures += 1
        acc.cov.gap(account_id=account_id, region=GLOBAL, collector="iam", resource_id=rarn,
                    operation="ListAttachedRolePolicies/GetPolicyVersion", error=_error_code(exc) or type(exc).__name__,
                    controls=[])
    try:
        for ip_name in _iter(iam, "list_role_policies", "PolicyNames", RoleName=rname):
            doc = iam.get_role_policy(RoleName=rname, PolicyName=ip_name).get("PolicyDocument") or {}
            pol_arn = f"arn:aws:iam::{account_id}:inline-policy/{rname}/{ip_name}"
            for sidx, stmt in enumerate(_policy_statements(doc)):
                _add_statement(
                    acc, pid=rarn, pol_arn=pol_arn, pol_name=ip_name, sidx=sidx, stmt=stmt,
                    source_file=f"aws://{account_id}/iam/{rname}/{ip_name}",
                )
    except Exception as exc:
        policy_failures += 1
        acc.cov.gap(account_id=account_id, region=GLOBAL, collector="iam", resource_id=rarn,
                    operation="ListRolePolicies/GetRolePolicy", error=_error_code(exc) or type(exc).__name__,
                    controls=[])
    return policy_failures


# ---------------------------------------------------------------------------
# Regional services: EC2 (SGs, instances), RDS, Lambda, GuardDuty
# ---------------------------------------------------------------------------


def _scan_security_groups(acc: _Acc, ec2: Any, region: str) -> set[str]:
    """Returns the ids of groups with a world-open, non-ICMP inbound rule."""
    account_id = acc.account_id
    world_open: set[str] = set()
    for sg in _iter(ec2, "describe_security_groups", "SecurityGroups"):
        sgid = sg["GroupId"]
        sgname = sg.get("GroupName", sgid)
        if sg.get("VpcId"):
            acc.sg_vpcs.append({"sgid": sgid, "vpcid": sg["VpcId"]})
        open_ports: List[str] = []
        for idx, perm in enumerate(sg.get("IpPermissions", [])):
            proto = str(perm.get("IpProtocol", "-1"))
            fp = int(perm.get("FromPort", 0))
            tp = int(perm.get("ToPort", 65535))
            cidrs = [r.get("CidrIp") for r in perm.get("IpRanges", []) if r.get("CidrIp")] + [
                r.get("CidrIpv6") for r in perm.get("Ipv6Ranges", []) if r.get("CidrIpv6")
            ]
            for cidr in cidrs:
                rule_id = f"{sgid}:in:{idx}:{cidr}"
                rego_res = {
                    "resource_type": "AWSIpPermissionInbound",
                    "ip_range": cidr,
                    "protocol": proto,
                    "fromport": fp,
                    "toport": tp,
                }
                acc.item(
                    rego_res,
                    rid=sgid,
                    name=sgname,
                    source_file=f"aws://{account_id}/{region}/ec2/{sgid}",
                    hcl_before=json.dumps(rego_res, indent=2),
                    region=region,
                )
                if cidr in _WORLD:
                    acc.net_rules.append(
                        {
                            "rgid": cidr,
                            "rgrange": cidr,
                            "ruleid": rule_id,
                            "fp": fp,
                            "tp": tp,
                            "proto": proto,
                            "sgid": sgid,
                            "sgname": sgname,
                        }
                    )
                    if proto.strip().lower() not in _ICMP:
                        world_open.add(sgid)
                        open_ports.append("all" if proto == "-1" else f"{proto}/{fp}-{tp}")
        acc.row(
            resource_id=f"arn:aws:ec2:{region}:{account_id}:security-group/{sgid}",
            name=sgname,
            rtype="aws_security_group",
            region=region,
            tags=normalize_tags(sg.get("Tags")),
            node_id=sgid,
            details={
                "vpc_id": sg.get("VpcId"),
                "internet_open_ports": open_ports,
                "reachability": REACH_CONFIG if open_ports else None,
                "reachability_note": (
                    "Inbound rule open to the internet. Actual reachability also depends on attachment, "
                    "public addressing, routing and network ACLs."
                    if open_ports
                    else None
                ),
            },
        )
    return world_open


def _scan_instances(acc: _Acc, ec2: Any, region: str, world_open: set[str]) -> None:
    account_id = acc.account_id
    for reservation in _iter(ec2, "describe_instances", "Reservations"):
        for inst in reservation.get("Instances", []) or []:
            state = str((inst.get("State") or {}).get("Name", "")).lower()
            if state in ("terminated", "shutting-down"):
                continue
            iid = inst.get("InstanceId", "")
            tags = normalize_tags(inst.get("Tags"))
            public_ip = inst.get("PublicIpAddress")
            sg_ids = [g.get("GroupId") for g in inst.get("SecurityGroups", []) or [] if g.get("GroupId")]
            prof_arn = (inst.get("IamInstanceProfile") or {}).get("Arn")
            role_arns = acc.profile_roles.get(prof_arn, []) if prof_arn else []
            open_sgs = [s for s in sg_ids if s in world_open]
            exposed = bool(public_ip) and bool(open_sgs) and state in ("running", "pending", "stopped", "stopping", "")
            role = role_arns[0] if role_arns else None
            acc.row(
                resource_id=f"arn:aws:ec2:{region}:{account_id}:instance/{iid}",
                name=tags.get("Name") or iid,
                rtype="aws_instance",
                region=region,
                tags=tags,
                node_id=None,
                entry_node=role if exposed else None,
                entry_reason=(
                    f"EC2 instance {iid} has public IP {public_ip} and security group(s) {', '.join(open_sgs)} open to the internet"
                    if exposed
                    else None
                ),
                details={
                    "instance_id": iid,
                    "state": state,
                    "public_ip": public_ip,
                    "security_groups": sg_ids,
                    "instance_profile": prof_arn,
                    "role_node": role,
                    "internet_exposed": exposed,
                    "reachability": REACH_POTENTIAL if exposed else (REACH_CONFIG if open_sgs else None),
                    "reachability_note": (
                        "Public IP and an internet-open security group are both present; routing and network "
                        "ACLs were not evaluated."
                        if exposed
                        else ("Attached to an internet-open security group but has no public IP." if open_sgs else None)
                    ),
                },
            )


def _scan_volumes(acc, ec2, region):
    for volume in _iter(ec2, "describe_volumes", "Volumes"):
        attached = volume.get("Attachments")
        state = "unknown"
        if volume.get("State") == "available" and attached == []:
            state = "unattached"
        elif attached:
            state = "attached"
        created = volume.get("CreateTime")
        acc.row(resource_id=volume["VolumeId"], name=volume["VolumeId"], rtype="aws_ebs_volume",
                region=region, details={"attachment_state": state, "detached_since": None,
                                       "creation_time": created.isoformat() if created else None,
                                       "encrypted": volume.get("Encrypted")})


def _scan_addresses(acc, ec2, region):
    for address in _iter(ec2, "describe_addresses", "Addresses"):
        allocation = address.get("AllocationId")
        if allocation:
            associated = any(address.get(k) for k in ("AssociationId", "InstanceId", "NetworkInterfaceId"))
            acc.row(resource_id=allocation, name=allocation, rtype="aws_eip", region=region,
                    details={"attachment_state": "attached" if associated else "unattached", "detached_since": None})


def _scan_snapshots(acc, rds, region, cluster):
    kind = "DBClusterSnapshot" if cluster else "DBSnapshot"
    snapshots = (_iter(rds, "describe_db_cluster_snapshots", "DBClusterSnapshots") if cluster
                 else _iter(rds, "describe_db_snapshots", "DBSnapshots"))
    for snap in snapshots:
        identifier = snap[kind + "Identifier"]
        created = snap.get("SnapshotCreateTime")
        acc.row(resource_id=snap.get(kind + "Arn") or identifier, name=identifier,
                rtype="aws_db_cluster_snapshot" if cluster else "aws_db_snapshot", region=region,
                details={"creation_time": created.isoformat() if created else None,
                         "source_database": snap.get("DBClusterIdentifier" if cluster else "DBInstanceIdentifier"),
                         "snapshot_type": snap.get("SnapshotType"), "snapshot_shared": "unknown",
                         "encrypted": snap.get("StorageEncrypted" if cluster else "Encrypted")})


def _scan_rds(acc: _Acc, rds: Any, region: str) -> None:
    account_id = acc.account_id
    for db in _iter(rds, "describe_db_instances", "DBInstances"):
        dbid = db["DBInstanceIdentifier"]
        rego_res = {
            "resource_type": "AWSRDSInstance",
            "storage_encrypted": bool(db.get("StorageEncrypted", False)),
        }
        acc.item(
            rego_res,
            rid=dbid,
            name=dbid,
            source_file=f"aws://{account_id}/{region}/rds/{dbid}",
            hcl_before=json.dumps(rego_res, indent=2),
            region=region,
        )
        acc.row(
            resource_id=db.get("DBInstanceArn") or f"arn:aws:rds:{region}:{account_id}:db:{dbid}",
            name=dbid,
            rtype="aws_db_instance",
            region=region,
            tags=normalize_tags(db.get("TagList")),
            details={
                "engine": db.get("Engine"),
                "publicly_accessible": bool(db.get("PubliclyAccessible", False)),
                "storage_encrypted": bool(db.get("StorageEncrypted", False)),
                "reachability": REACH_CONFIG if db.get("PubliclyAccessible") else None,
                # Encrypting an existing instance means snapshot, encrypted copy, restore and cut-over.
                "remediation_route": None if db.get("StorageEncrypted") else "human_review",
                "remediation_note": (
                    None
                    if db.get("StorageEncrypted")
                    else "Existing storage cannot be encrypted in place: plan a snapshot, encrypted copy, restore "
                    "and cut-over, with backup and rollback evidence."
                ),
            },
        )


def _lambda_policy_allows_public_url(policy_doc: Any) -> Optional[bool]:
    """True if a resource-policy statement lets anyone invoke the function URL (Principal "*" allowing
    lambda:InvokeFunctionUrl or lambda:*). None if the document cannot be interpreted."""
    if isinstance(policy_doc, str):
        try:
            doc = json.loads(unquote(policy_doc))
        except Exception:
            return None  # unreadable policy: unknown, so the caller keeps the function as exposed
    else:
        doc = policy_doc
    if not isinstance(doc, dict):
        return None
    for st in _policy_statements(doc):
        if str(st.get("Effect", "")).lower() != "allow":
            continue
        princ = st.get("Principal")
        anyone = princ == "*" or (isinstance(princ, dict) and "*" in _list_or_empty(princ.get("AWS")))
        acts = [str(a).lower() for a in _list_or_empty(st.get("Action"))]
        if anyone and any(a in ("lambda:invokefunctionurl", "lambda:*", "*") for a in acts):
            return True
    return False


def _scan_lambda(acc: _Acc, lam: Any, region: str) -> None:
    """Functions, their URL auth type and, for AuthType NONE, the resource-policy evidence.

    AuthType NONE alone does not make a URL public: the function's resource policy must also
    allow lambda:InvokeFunctionUrl to everyone. An unreadable policy keeps the function as an
    entry candidate (labelled "configuration observed") so a real exposure is not hidden.
    """
    url_failures = 0
    for fn in _iter(lam, "list_functions", "Functions"):
        fname = fn.get("FunctionName", "")
        farn = fn.get("FunctionArn") or f"arn:aws:lambda:{region}:{acc.account_id}:function:{fname}"
        role = fn.get("Role")
        auth: Optional[str] = None
        try:
            auth = str(lam.get_function_url_config(FunctionName=fname).get("AuthType") or "") or None
        except Exception as exc:
            if _error_code(exc) != "ResourceNotFoundException":
                url_failures += 1
                acc.cov.gap(account_id=acc.account_id, region=region, collector="lambda", resource_id=farn,
                            operation="GetFunctionUrlConfig", error=_error_code(exc) or type(exc).__name__,
                            controls=["public_access"])
        policy_public: Optional[bool] = None
        if auth == "NONE":
            try:
                policy_public = _lambda_policy_allows_public_url(lam.get_policy(FunctionName=fname).get("Policy"))
            except Exception as exc:
                policy_public = False if _error_code(exc) == "ResourceNotFoundException" else None
        if auth != "NONE":
            reach, note, entry = None, None, False
        elif policy_public is True:
            reach = REACH_POTENTIAL
            note = "Function URL with AuthType NONE and a resource policy that lets anyone invoke it."
            entry = True
        elif policy_public is False:
            reach = REACH_CONFIG
            note = "Function URL has AuthType NONE, but no resource-policy statement allows public invocation."
            entry = False
        else:
            reach = REACH_CONFIG
            note = "Function URL has AuthType NONE; the resource policy could not be read, so it is treated as exposed."
            entry = True
        acc.row(
            resource_id=farn,
            name=fname,
            rtype="aws_lambda_function",
            region=region,
            node_id=None,
            entry_node=role if (entry and role) else None,
            entry_reason=f"Lambda {fname}: {note}" if entry else None,
            details={
                "runtime": fn.get("Runtime"),
                "role_node": role,
                "function_url_auth_type": auth,
                "resource_policy_allows_public": policy_public,
                "internet_exposed": entry,
                "reachability": reach,
                "reachability_note": note,
            },
        )
    if url_failures:
        acc.warn(f"Function URL settings could not be read for {url_failures} Lambda function(s) in {region}.")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def scan_aws_account(
    profile: Optional[str] = None,
    role_arn: Optional[str] = None,
    external_id: Optional[str] = None,
    region: str = "ap-south-1",
    *,
    regions: Optional[List[str]] = None,
    targets: Optional[List[Dict[str, Any]]] = None,
    on_progress: Optional[ProgressFn] = None,
    asset_advisories: bool = False,
    approved_regions: Optional[List[str]] = None,
    session: Any = None,
    use_opa: bool = True,
) -> Dict[str, Any]:
    """Run the iam_guard Step Zero check for every target, then scan AWS control-plane metadata only.

    `targets`: [{"profile"?, "role_arn"?, "external_id"?, "label"?}] scanned one after another and
    merged; without it the single profile/role_arn/external_id identity is used. `regions`: regions
    for regional services (EC2, RDS, Lambda, GuardDuty); IAM and S3 listing are global and run once
    per account. `session` (single target only) injects a ready boto3-like session.
    A failure in one service or region becomes a scan warning, not a failed scan.
    """
    region_list = _dedupe(list(regions or [])) or [region]
    primary = region if region in region_list else region_list[0]
    multi = bool(targets)
    target_list: List[Dict[str, Any]] = (
        [dict(t or {}) for t in targets]
        if targets
        else [{"profile": profile, "role_arn": role_arn, "external_id": external_id, "label": None}]
    )
    approved = approved_regions or [region]
    config = _client_config()
    cfg: Dict[str, Any] = {"config": config} if config is not None else {}
    scan_warnings: List[str] = []
    counts: Dict[str, Any] = {"accounts": 0, "regions": len(region_list), "resources": 0}
    cov = CoverageRecorder("aws")
    cov.regions(region_list)

    # ---- Phase 1: auth_check. Every identity passes iam_guard before ANY resource read. ----
    authed: List[Dict[str, Any]] = []
    first_error: Optional[BaseException] = None
    _emit(on_progress, "auth_check", 0.0, counts)
    for ti, tgt in enumerate(target_list):
        label = str(tgt.get("label") or tgt.get("role_arn") or tgt.get("profile") or f"target-{ti + 1}")
        try:
            if session is not None and not multi:
                aws_session = session
            else:
                aws_session = _build_boto_session(
                    profile=tgt.get("profile"),
                    role_arn=tgt.get("role_arn") or tgt.get("roleArn"),
                    external_id=tgt.get("external_id") or tgt.get("externalId"),
                    region=primary,
                )
            # MANDATORY STEP ZERO: verify control-plane-only IAM access BEFORE touching resources
            identity_name, policy_docs = fetch_identity_policy_documents(aws_session)
            forbidden = find_forbidden_permissions(policy_docs)
            watchlist = find_watchlist_permissions(policy_docs)
            if forbidden:
                raise IamGuardBlockedError(
                    f"Scan blocked by privacy.iam_guard for identity '{identity_name}'"
                    + (f" (target {label})" if multi else "")
                    + f": forbidden data-plane permissions detected ({', '.join(forbidden)}). "
                    "Use ArgusScannerRole or the ArgusReadOnly permission set (deploy/aws/argus-scanner-policy.json), "
                    "which allow only metadata reads.",
                    forbidden=forbidden,
                    identity=identity_name,
                )
            sts = aws_session.client("sts", region_name=primary, **cfg)
            caller = sts.get_caller_identity()
            account_id = str(caller.get("Account", "unknown"))
        except IamGuardBlockedError:
            raise
        except Exception as exc:
            if not multi:
                raise
            first_error = first_error or exc
            scan_warnings.append(f"Target {label}: could not authenticate ({_short_error(exc)}); it was skipped.")
            cov.skipped_target(label, f"could not authenticate ({_short_error(exc)})")
            _emit(on_progress, "auth_check", (ti + 1) / len(target_list), counts)
            continue
        if any(a["account_id"] == account_id for a in authed):
            scan_warnings.append(f"Target {label}: account {account_id} was already scanned through another target; skipped.")
        else:
            authed.append(
                {
                    "session": aws_session,
                    "account_id": account_id,
                    "label": str(tgt.get("label") or account_id),
                    "identity": identity_name,
                    "watchlist": list(watchlist),
                }
            )
            counts["accounts"] = len(authed)
            cov.account(account_id)
        _emit(on_progress, "auth_check", (ti + 1) / len(target_list), counts)

    if not authed:
        raise RuntimeError(
            f"No AWS target could be scanned: {_short_error(first_error) if first_error else 'no targets given'}"
        )

    # ---- Phase 2: enumerate. Global services once per account, regional services per region. ----
    accs: List[_Acc] = []
    total_steps = len(authed) * (1 + len(region_list))
    step = 0
    _emit(on_progress, "enumerate", 0.0, counts)
    for a in authed:
        account_id = a["account_id"]
        aws_session = a["session"]
        prefix = f"[{a['label']}] " if multi else ""

        def warn(msg: str, _prefix: str = prefix) -> None:
            scan_warnings.append(_prefix + msg)

        acc = _Acc(account_id, a["label"], warn, cov)
        accs.append(acc)

        def client(name: str, rgn: str, collectors: Tuple[str, ...] = ()) -> Any:
            try:
                return aws_session.client(name, region_name=rgn, **cfg)
            except Exception as exc:
                warn(f"{name} client unavailable in {rgn} ({_short_error(exc)}); skipped.")
                for col in collectors:
                    cov.collector(account_id, GLOBAL if col in ("s3", "iam", "account_summary") else rgn, col,
                                  UNREADABLE, f"{name} client unavailable")
                return None

        # Global: S3 + IAM + account summary
        try:
            s3control: Any = aws_session.client("s3control", region_name=primary, **cfg)
        except Exception:
            s3control = None  # evidence enrichment only; absence is reported as "unknown"
        _account_public_access_block(acc, s3control)
        s3 = client("s3", primary, ("s3",))
        if s3 is not None:
            _scan_s3(acc, s3, primary, approved, scan_regions=region_list)
        iam = client("iam", primary, ("iam", "account_summary"))
        mfa_enabled: Optional[bool] = None
        if iam is not None:
            _scan_iam(acc, iam)
            mfa_enabled = _account_mfa_enabled(iam)
            cov.collector(
                account_id, GLOBAL, "account_summary",
                COMPLETE if mfa_enabled is not None else UNREADABLE,
                None if mfa_enabled is not None else "iam:GetAccountSummary failed",
            )
        step += 1
        counts["resources"] = sum(len(x.resources) for x in accs)
        _emit(on_progress, "enumerate", step / total_steps, counts)

        trail_summary: List[Dict[str, Any]] = []
        ct_logging: Optional[bool] = None
        for rgn in region_list:

            def regional(collector: str, label: str, fn: Callable[[], Any]) -> Any:
                try:
                    out = fn()
                except Exception as exc:
                    warn(f"{label} in {rgn} could not be read ({_short_error(exc)}).")
                    cov.collector(account_id, rgn, collector, UNREADABLE, _short_error(exc))
                    return None
                cov.collector(account_id, rgn, collector, COMPLETE)
                return out

            ec2 = client("ec2", rgn, ("ec2_security_groups", "ec2_instances") +
                         (("ebs_volumes", "elastic_ips") if asset_advisories else ()))
            world_open: set[str] = set()
            if ec2 is not None:
                world_open = regional("ec2_security_groups", "EC2 security groups",
                                      lambda: _scan_security_groups(acc, ec2, rgn)) or set()
                regional("ec2_instances", "EC2 instances", lambda: _scan_instances(acc, ec2, rgn, world_open))
            if asset_advisories and ec2 is not None:
                regional("ebs_volumes", "EBS volumes", lambda: _scan_volumes(acc, ec2, rgn))
                regional("elastic_ips", "Elastic IPs", lambda: _scan_addresses(acc, ec2, rgn))
            rds = client("rds", rgn, ("rds",) + (("rds_snapshots", "rds_cluster_snapshots") if asset_advisories else ()))
            if rds is not None:
                regional("rds", "RDS instances", lambda: _scan_rds(acc, rds, rgn))
                if asset_advisories:
                    regional("rds_snapshots", "RDS snapshots", lambda: _scan_snapshots(acc, rds, rgn, False))
                    regional("rds_cluster_snapshots", "RDS cluster snapshots", lambda: _scan_snapshots(acc, rds, rgn, True))
            lam = client("lambda", rgn, ("lambda",))
            if lam is not None:
                regional("lambda", "Lambda functions", lambda: _scan_lambda(acc, lam, rgn))

            if rgn == primary:
                ct = client("cloudtrail", rgn, ("cloudtrail",))
                if ct is not None:
                    ct_logging, trail_summary = _cloudtrail_logging(aws_session, ct, rgn, config)
                    multi_region = any(t.get("multi_region") and t.get("is_logging") for t in trail_summary)
                    cov.collector(
                        account_id, rgn, "cloudtrail",
                        COMPLETE if ct_logging is not None else UNREADABLE,
                        None if ct_logging is not None else "trail status could not be read",
                        evidence={
                            # Scope recorded as configuration evidence. Event selectors (management vs data
                            # events), delivery health and whether anyone monitors alerts are not evaluated.
                            "trails": trail_summary,
                            "any_trail_logging": ct_logging,
                            "multi_region_trail_logging": multi_region,
                            "not_evaluated": ["event selectors", "log delivery status", "alert monitoring"],
                        },
                    )
            try:
                gd: Any = aws_session.client("guardduty", region_name=rgn, **cfg)
            except Exception:
                gd = None
            gd_enabled = _guardduty_enabled(gd)
            if gd_enabled is None:
                warn(f"Could not read GuardDuty detectors in {rgn}; GuardDuty was not evaluated.")
            cov.collector(
                account_id, rgn, "guardduty",
                COMPLETE if gd_enabled is not None else UNREADABLE,
                None if gd_enabled is not None else "detectors could not be read",
                evidence={"detector_enabled": gd_enabled,
                          "not_evaluated": ["protection plans", "finding export", "alert monitoring"]},
            )

            if rgn == primary:
                # Account-level controls: root MFA, CloudTrail actually logging, GuardDuty enabled.
                if mfa_enabled is None:
                    warn("Could not read iam:GetAccountSummary; root-account MFA was not evaluated.")
                if ct_logging is None:
                    warn("Could not read CloudTrail trail status; logging was not evaluated.")
                account_res: Dict[str, Any] = {"resource_type": "AWSAccount"}
                # Only signals we could actually read are evaluated. The MFA rule treats a missing flag
                # as a violation, so an unreadable MFA status is a scan warning, not a finding.
                if mfa_enabled is not None:
                    account_res["account_mfa_enabled"] = mfa_enabled
                if ct_logging is not None:
                    account_res["cloudtrail_enabled"] = ct_logging
                if gd_enabled is not None:
                    account_res["guardduty_enabled"] = gd_enabled
                if mfa_enabled is not None or ct_logging is not None or gd_enabled is not None:
                    if mfa_enabled is None:
                        # Keep the account item for the CloudTrail/GuardDuty rules without asserting MFA state.
                        account_res["account_mfa_enabled"] = True
                        account_res["_mfa_unknown"] = True
                    acc.item(
                        account_res,
                        rid=account_id,
                        name=f"aws-account-{account_id}",
                        source_file=f"aws://{account_id}/{rgn}/account",
                        hcl_before=json.dumps(
                            {
                                "root_mfa_enabled": mfa_enabled,
                                "cloudtrail_trails": trail_summary,
                                "guardduty_enabled": gd_enabled,
                            },
                            indent=2,
                        ),
                        region=rgn,
                    )
            elif gd_enabled is not None:
                # GuardDuty is regional: other scanned regions get their own detection item.
                acc.item(
                    {
                        "resource_type": "AWSAccount",
                        "account_mfa_enabled": True,
                        "_mfa_evaluated_in": primary,
                        "guardduty_enabled": gd_enabled,
                    },
                    rid=f"{account_id}:{rgn}",
                    name=f"aws-account-{account_id} ({rgn})",
                    source_file=f"aws://{account_id}/{rgn}/account",
                    hcl_before=json.dumps({"region": rgn, "guardduty_enabled": gd_enabled}, indent=2),
                    region=rgn,
                )
            step += 1
            counts["resources"] = sum(len(x.resources) for x in accs)
            _emit(on_progress, "enumerate", step / total_steps, counts)

    # ---- Evaluate (Rego via OPA, or the shared deterministic mirror) and merge ----
    eval_items = [it for acc in accs for it in acc.eval_items]
    verdicts, opa_used, opa_bin, eval_warning = evaluate_rego_items(eval_items, use_opa=use_opa)
    if eval_warning:
        scan_warnings.append(eval_warning)

    raw_findings: List[Dict[str, Any]] = []
    seen = set()
    for idx, (rego_res, meta) in enumerate(eval_items):
        deny_set, warn_set = verdicts[idx]
        for rule_id in sorted(deny_set | warn_set):
            key = (meta.get("account_id"), meta["id"], rule_id)
            if key in seen:
                continue
            seen.add(key)
            raw_findings.append(
                {
                    "finding_id": f"F-AWS-{len(raw_findings) + 1:03d}",
                    "rule_id": rule_id,
                    "resource_id": meta["id"],
                    "resource_name": meta["name"],
                    "resource_type": rego_res["resource_type"],
                    "is_warning": rule_id in warn_set and rule_id not in deny_set,
                    "source_file": meta["source_file"],
                    "resource_incarnation": meta.get("resource_incarnation"),
                    "hcl_before": meta["hcl_before"],
                    "attributes": dict(rego_res),
                    "source": "live",
                    "account_id": meta.get("account_id"),
                    "region": meta.get("region"),
                    "resource_address": None,
                }
            )

    def _merge(attr: str, key: Optional[str] = None) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        seen_ids: set[str] = set()
        for acc in accs:
            for row in getattr(acc, attr):
                if key is not None:
                    if row.get(key) in seen_ids:
                        continue
                    seen_ids.add(row.get(key))
                out.append(row)
        return out

    session_graph = LocalCartographySession(
        principals=_merge("principals", "id"),
        keys=_merge("keys"),
        trusts=_merge("trusts"),
        buckets=_merge("buckets", "id"),
        bucket_tags=[],
        statements=_merge("statements"),
        net_rules=_merge("net_rules"),
        sg_vpcs=_merge("sg_vpcs"),
    )
    resources = _merge("resources")
    account_ids = [a["account_id"] for a in authed]
    watchlist_all: List[str] = []
    for a in authed:
        for w in a["watchlist"]:
            entry = f"[{a['label']}] {w}" if multi else w
            if entry not in watchlist_all:
                watchlist_all.append(entry)
    counts["resources"] = len(resources)
    _emit(on_progress, "enumerate", 1.0, counts)

    first = authed[0]
    if len(account_ids) == 1 and len(region_list) == 1:
        target = f"aws://{first['account_id']}/{primary}"
    else:
        target = f"aws://{'+'.join(account_ids)}/{'+'.join(region_list)}"
    return {
        "source_type": "aws",
        "target": target,
        "account_id": first["account_id"],
        "account_ids": account_ids,
        "accounts": [
            {"account_id": a["account_id"], "label": a["label"], "identity": a["identity"], "watchlist": a["watchlist"]}
            for a in authed
        ],
        "region": primary,
        "regions": region_list,
        "identity": first["identity"],
        "watchlist_warnings": watchlist_all,
        "scan_warnings": scan_warnings,
        "opa_used": opa_used,
        "opa_bin": opa_bin,
        "raw_findings": raw_findings,
        "session": session_graph,
        "resources": resources,
        "coverage": cov.to_dict(),
    }
