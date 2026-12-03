"""
ARGUS Phase 7 - the Patch-IR compiler and its inverse.

    compile_patch(patch, resource)      -> dict   deterministic: Terraform attribute changes, boto3 calls, inverse Patch-IR
    apply_ops(fields, patch)            -> dict   the simulated post-patch attribute state (copy; input untouched)
    invert(patch, before_fields)        -> dict   the Patch-IR that restores `before_fields`

`patch` is a Patch-IR object whose identifiers have already been rehydrated from the vault (the compiler works on
real resource names because the output is meant for the customer's own tooling; it never leaves the machine).
`resource` describes the target before the patch:

    {"resource_type": "AWSS3Bucket", "resource_id": "<arn or id>", "resource_name": "<name>",
     "resource_address": "aws_s3_bucket.x" | None, "fields": {...attributes the rule reads...}}

The compiler never executes anything. It produces a plan that a human or the Phase 7 applier can run, plus the
inverse plan for rollback. Values ARGUS cannot know (a trusted CIDR, a log bucket, a retention period) are emitted as
`<placeholder>` strings and listed in `requires_input`; a change with open inputs is never auto-applied.

Operations that add or remove access (add_policy_statement, remove_policy_statement), and attributes that cannot be
changed in place (RDS storage encryption, root-account MFA, the data region), compile to `compilable: False` or
`disruptive: True`. The pipeline routes those to human review whatever M2 says.
"""

from __future__ import annotations

import copy
import json
from typing import Any, Dict, List, Optional, Tuple

PLACEHOLDER_CIDR = "INTERNAL_CIDR"
ACCESS_OPS = ("add_policy_statement", "remove_policy_statement")
ATTR_OPS = ("set_attr", "enable_feature", "restrict_cidr", "set_lifecycle_rule")
PUBLIC_FLAGS = ("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets")
_PAB_KEYS = {"block_public_acls": "BlockPublicAcls", "block_public_policy": "BlockPublicPolicy",
             "ignore_public_acls": "IgnorePublicAcls", "restrict_public_buckets": "RestrictPublicBuckets"}


class CompileError(ValueError):
    """The patch is not a Patch-IR object the compiler can read."""


def _ops(patch: Dict[str, Any]) -> List[Dict[str, Any]]:
    ops = patch.get("ops") if isinstance(patch, dict) else None
    if not isinstance(ops, list) or not ops or not all(isinstance(o, dict) for o in ops):
        raise CompileError("patch has no list of ops")
    return ops


def is_escalate_only(patch: Dict[str, Any]) -> bool:
    try:
        return all(o.get("op") == "escalate" for o in _ops(patch))
    except CompileError:
        return False


def apply_ops(fields: Dict[str, Any], patch: Dict[str, Any]) -> Dict[str, Any]:
    """Post-patch attribute state. Attribute ops write `value` to `attr`; escalate and access ops change no field."""
    after = copy.deepcopy(dict(fields or {}))
    for op in _ops(patch):
        if op.get("op") in ATTR_OPS and isinstance(op.get("attr"), str) and "value" in op:
            after[op["attr"]] = copy.deepcopy(op["value"])
    return after


def invert(patch: Dict[str, Any], before_fields: Dict[str, Any]) -> Dict[str, Any]:
    """Patch-IR that restores the attributes this patch writes to their values in `before_fields`.

    The inverse uses plain set_attr ops (a rollback is not a remediation, so it is not bound by the forward op
    vocabulary). Escalate ops have nothing to undo. Access ops cannot be inverted without the removed statement and
    raise CompileError.
    """
    out_ops: List[Dict[str, Any]] = []
    seen = set()
    for op in _ops(patch):
        kind = op.get("op")
        if kind == "escalate":
            continue
        if kind in ACCESS_OPS:
            raise CompileError(f"{kind} has no automatic inverse")
        attr = op.get("attr")
        if kind in ATTR_OPS and isinstance(attr, str) and attr not in seen:
            seen.add(attr)
            out_ops.append({"op": "set_attr", "attr": attr, "value": copy.deepcopy((before_fields or {}).get(attr))})
    if not out_ops:
        out_ops = [{"op": "escalate", "reason": "nothing to roll back: the patch changed no attribute"}]
    return {"finding_id": patch.get("finding_id"), "resource_ref": patch.get("resource_ref"), "ops": out_ops,
            "rationale_ref": patch.get("rationale_ref"), "inverse_of": _digest(patch)}


def _digest(obj: Any) -> str:
    import hashlib
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()[:16]


def _bucket_name(resource: Dict[str, Any]) -> str:
    name = resource.get("resource_name") or (resource.get("fields") or {}).get("name")
    if name:
        return str(name)
    rid = str(resource.get("resource_id") or "")
    return rid.split(":::", 1)[1] if rid.startswith("arn:aws:s3:::") else rid


def _call(service: str, operation: str, params: Dict[str, Any]) -> Dict[str, Any]:
    return {"service": service, "operation": operation, "params": params}


def _placeholders(obj: Any) -> List[str]:
    found: List[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for v in node.values():
                walk(v)
        elif isinstance(node, (list, tuple)):
            for v in node:
                walk(v)
        elif isinstance(node, str) and node.startswith("<") and node.endswith(">") and node not in found:
            found.append(node)

    walk(obj)
    return found


# ---------------------------------------------------------------------------------------------- per-type compilers
# Each returns (terraform_changes, forward_calls, inverse_calls, notes, flags) for the attributes that changed.

def _s3(resource, before, after, changed) -> Tuple[list, list, list, list, dict]:
    bucket = _bucket_name(resource)
    addr = resource.get("resource_address") or "aws_s3_bucket.<name>"
    tf, fwd, inv, notes, flags = [], [], [], [], {}

    if changed & {"default_encryption", "encryption_algorithm"}:
        alg = after.get("encryption_algorithm")
        if not alg or str(alg).strip().lower() in ("none", "null", "false", "disabled"):
            alg = "AES256"  # turning encryption on with no algorithm named: the S3 default, SSE-S3
        if after.get("default_encryption") is True or "encryption_algorithm" in changed:
            tf.append({"resource": "aws_s3_bucket_server_side_encryption_configuration", "for": addr,
                       "attr": "rule.apply_server_side_encryption_by_default.sse_algorithm",
                       "before": before.get("encryption_algorithm"), "after": alg})
            rule: Dict[str, Any] = {"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": alg}}
            if str(alg).startswith("aws:kms"):
                rule["BucketKeyEnabled"] = True
            fwd.append(_call("s3", "put_bucket_encryption",
                             {"Bucket": bucket, "ServerSideEncryptionConfiguration": {"Rules": [rule]}}))
            if before.get("default_encryption") is True and before.get("encryption_algorithm"):
                inv.append(_call("s3", "put_bucket_encryption", {"Bucket": bucket, "ServerSideEncryptionConfiguration": {
                    "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": before["encryption_algorithm"]}}]}}))
            else:
                inv.append(_call("s3", "delete_bucket_encryption", {"Bucket": bucket}))
                notes.append("Rollback removes the bucket default; S3 then applies its own SSE-S3 default, "
                             "so the inverse is not byte-exact.")
                flags["inverse_exact"] = False

    pab = changed & set(PUBLIC_FLAGS)
    if pab:
        for flag in sorted(pab):
            tf.append({"resource": "aws_s3_bucket_public_access_block", "for": addr, "attr": flag,
                       "before": before.get(flag), "after": after.get(flag)})
        fwd.append(_call("s3", "put_public_access_block", {"Bucket": bucket, "PublicAccessBlockConfiguration": {
            _PAB_KEYS[f]: bool(after.get(f)) for f in PUBLIC_FLAGS}}))
        inv.append(_call("s3", "put_public_access_block", {"Bucket": bucket, "PublicAccessBlockConfiguration": {
            _PAB_KEYS[f]: bool(before.get(f)) for f in PUBLIC_FLAGS}}))

    if "versioning_status" in changed:
        tf.append({"resource": "aws_s3_bucket_versioning", "for": addr, "attr": "versioning_configuration.status",
                   "before": before.get("versioning_status"), "after": after.get("versioning_status")})
        fwd.append(_call("s3", "put_bucket_versioning",
                         {"Bucket": bucket, "VersioningConfiguration": {"Status": after.get("versioning_status")}}))
        inv.append(_call("s3", "put_bucket_versioning", {"Bucket": bucket, "VersioningConfiguration": {"Status": "Suspended"}}))
        notes.append("S3 versioning can only be suspended, never returned to 'never enabled'; existing versions stay.")
        flags["inverse_exact"] = False

    if "has_lifecycle_expiration" in changed:
        tf.append({"resource": "aws_s3_bucket_lifecycle_configuration", "for": addr, "attr": "rule.expiration.days",
                   "before": None, "after": "<retention-days>"})
        fwd.append(_call("s3", "put_bucket_lifecycle_configuration", {"Bucket": bucket, "LifecycleConfiguration": {
            "Rules": [{"ID": "argus-dpdp-rule8-retention", "Status": "Enabled", "Filter": {"Prefix": ""},
                       "Expiration": {"Days": "<retention-days>"}}]}}))
        inv.append(_call("s3", "delete_bucket_lifecycle", {"Bucket": bucket}))
        notes.append("put_bucket_lifecycle_configuration replaces every existing lifecycle rule on the bucket.")

    if "logging_enabled" in changed:
        tf.append({"resource": "aws_s3_bucket_logging", "for": addr, "attr": "target_bucket",
                   "before": None, "after": "<log-bucket>"})
        fwd.append(_call("s3", "put_bucket_logging", {"Bucket": bucket, "BucketLoggingStatus": {
            "LoggingEnabled": {"TargetBucket": "<log-bucket>", "TargetPrefix": f"{bucket}/"}}}))
        inv.append(_call("s3", "put_bucket_logging", {"Bucket": bucket, "BucketLoggingStatus": {}}))
    return tf, fwd, inv, notes, flags


def _sg_ingress(resource, before, after, changed):
    tf, fwd, inv, notes, flags = [], [], [], [], {}
    if "ip_range" not in changed:
        return tf, fwd, inv, notes, flags
    gid = str(resource.get("resource_id") or "<security-group-id>")
    proto = str(before.get("protocol") or "tcp")
    fp, tp = before.get("fromport"), before.get("toport")
    old, new = str(before.get("ip_range")), after.get("ip_range")
    new = "<trusted-cidr>" if new in (None, PLACEHOLDER_CIDR) else str(new)
    v6 = ":" in old

    def perm(cidr: str) -> Dict[str, Any]:
        rng = {"Ipv6Ranges": [{"CidrIpv6": cidr}]} if v6 else {"IpRanges": [{"CidrIp": cidr}]}
        p: Dict[str, Any] = {"IpProtocol": proto, **rng}
        if fp is not None:
            p["FromPort"] = int(fp)
        if tp is not None:
            p["ToPort"] = int(tp)
        return p

    tf.append({"resource": "aws_security_group", "for": resource.get("resource_address") or gid,
               "attr": "ingress.cidr_blocks" if not v6 else "ingress.ipv6_cidr_blocks", "before": old, "after": new})
    # Authorize the trusted range first, then revoke the open one, so access is never cut mid-change.
    fwd.append(_call("ec2", "authorize_security_group_ingress", {"GroupId": gid, "IpPermissions": [perm(new)]}))
    fwd.append(_call("ec2", "revoke_security_group_ingress", {"GroupId": gid, "IpPermissions": [perm(old)]}))
    inv.append(_call("ec2", "authorize_security_group_ingress", {"GroupId": gid, "IpPermissions": [perm(old)]}))
    inv.append(_call("ec2", "revoke_security_group_ingress", {"GroupId": gid, "IpPermissions": [perm(new)]}))
    return tf, fwd, inv, notes, flags


def _rds(resource, before, after, changed):
    tf, fwd, inv, notes, flags = [], [], [], [], {}
    if "storage_encrypted" in changed:
        db = str(resource.get("resource_name") or resource.get("resource_id") or "<db-instance>")
        tf.append({"resource": "aws_db_instance", "for": resource.get("resource_address") or db,
                   "attr": "storage_encrypted", "before": before.get("storage_encrypted"), "after": True})
        snap, enc = f"{db}-argus-pre-encrypt", f"{db}-argus-encrypted"
        fwd += [_call("rds", "create_db_snapshot", {"DBInstanceIdentifier": db, "DBSnapshotIdentifier": snap}),
                _call("rds", "copy_db_snapshot", {"SourceDBSnapshotIdentifier": snap, "TargetDBSnapshotIdentifier": enc,
                                                  "KmsKeyId": "alias/aws/rds"}),
                _call("rds", "restore_db_instance_from_db_snapshot", {"DBInstanceIdentifier": "<new-db-instance-name>",
                                                                      "DBSnapshotIdentifier": enc})]
        notes.append("RDS storage encryption cannot be turned on in place: snapshot, copy encrypted, restore, then "
                     "switch the application endpoint. Downtime and a new endpoint; never automatic.")
        flags["disruptive"] = True
        flags["inverse_exact"] = False
    return tf, fwd, inv, notes, flags


def _account(resource, before, after, changed):
    tf, fwd, inv, notes, flags = [], [], [], [], {}
    if "cloudtrail_enabled" in changed:
        tf.append({"resource": "aws_cloudtrail", "for": "account", "attr": "enable_logging", "before": False, "after": True})
        fwd += [_call("cloudtrail", "create_trail", {"Name": "argus-dpdp-audit-trail", "S3BucketName": "<trail-bucket>",
                                                     "IsMultiRegionTrail": True, "EnableLogFileValidation": True}),
                _call("cloudtrail", "start_logging", {"Name": "argus-dpdp-audit-trail"})]
        inv.append(_call("cloudtrail", "stop_logging", {"Name": "argus-dpdp-audit-trail"}))
    if "guardduty_enabled" in changed:
        tf.append({"resource": "aws_guardduty_detector", "for": "account", "attr": "enable", "before": False, "after": True})
        fwd.append(_call("guardduty", "create_detector", {"Enable": True}))
        inv.append(_call("guardduty", "update_detector", {"DetectorId": "<detector-id>", "Enable": False}))
    if "account_mfa_enabled" in changed:
        notes.append("Root-account MFA needs a physical or virtual device registered by the account owner; it cannot "
                     "be applied by API.")
        flags["compilable"] = False
    return tf, fwd, inv, notes, flags


_BY_TYPE = {"AWSS3Bucket": _s3, "AWSIpPermissionInbound": _sg_ingress, "AWSRDSInstance": _rds, "AWSAccount": _account}
_NOT_IN_PLACE_ATTRS = {"region": "Moving data to an approved region is a migration, not a configuration change.",
                       "approved_regions": "The approved-region list is policy input, not a resource setting."}


def compile_patch(patch: Dict[str, Any], resource: Dict[str, Any]) -> Dict[str, Any]:
    """Deterministic plan for one rehydrated Patch-IR object. Never executes anything."""
    ops = _ops(patch)
    before = copy.deepcopy(dict(resource.get("fields") or {}))
    out: Dict[str, Any] = {
        "finding_id": patch.get("finding_id"), "resource_type": resource.get("resource_type"),
        "resource_id": resource.get("resource_id"), "compilable": True, "disruptive": False, "inverse_exact": True,
        "escalate_only": is_escalate_only(patch), "terraform": [], "boto3": [], "rollback_boto3": [],
        "inverse_patch": None, "requires_input": [], "notes": [], "patch_sha": _digest(patch),
    }
    if out["escalate_only"]:
        out["compilable"] = False
        out["notes"].append("escalate-only patch: nothing to compile")
        return out
    access = [o.get("op") for o in ops if o.get("op") in ACCESS_OPS]
    if access:
        out["compilable"] = False
        out["notes"].append(f"{', '.join(sorted(set(access)))} changes who can access what; ARGUS never compiles "
                            "access changes for automatic application.")
        return out

    after = apply_ops(before, patch)
    changed = {k for k in after if after.get(k) != before.get(k)}
    for attr, why in _NOT_IN_PLACE_ATTRS.items():
        if attr in changed:
            out["compilable"] = False
            out["notes"].append(why)
    handler = _BY_TYPE.get(str(resource.get("resource_type")))
    if handler is None:
        out["compilable"] = False
        out["notes"].append(f"no compiler for resource type {resource.get('resource_type')!r}")
        return out
    tf, fwd, inv, notes, flags = handler(resource, before, after, changed)
    out.update({"terraform": tf, "boto3": fwd, "rollback_boto3": inv})
    out["notes"] += notes
    for key in ("compilable", "disruptive", "inverse_exact"):
        if key in flags:
            out[key] = bool(flags[key]) if key != "compilable" else (out["compilable"] and bool(flags[key]))
    if out["compilable"] and not fwd:
        out["compilable"] = False
        out["notes"].append("the patch changes no attribute this compiler knows how to apply")
    out["requires_input"] = _placeholders(fwd)
    out["inverse_patch"] = invert(patch, before)
    return out


def auto_applicable(compiled: Optional[Dict[str, Any]]) -> Tuple[bool, str]:
    """Whether a compiled change could ever be applied without a person (before M2 is even asked)."""
    if not compiled:
        return False, "no compiled change"
    if compiled.get("escalate_only"):
        return False, "escalate-only patch"
    if not compiled.get("compilable"):
        return False, "change cannot be compiled for automatic application"
    if compiled.get("disruptive"):
        return False, "disruptive change (downtime or a new endpoint)"
    if compiled.get("requires_input"):
        return False, "needs operator input: " + ", ".join(compiled["requires_input"])
    return True, "compiled, non-disruptive, no open inputs"
