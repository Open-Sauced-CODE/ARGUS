"""Phase 7 step 2: the Patch-IR compiler and its inverse (remediate/compiler)."""

from __future__ import annotations

import pytest

from remediate import compiler as C

BUCKET = {
    "resource_type": "AWSS3Bucket", "resource_id": "arn:aws:s3:::acme-kyc", "resource_name": "acme-kyc",
    "resource_address": "aws_s3_bucket.kyc",
    "fields": {"resource_type": "AWSS3Bucket", "name": "acme-kyc", "default_encryption": False,
               "encryption_algorithm": "none", "block_public_acls": False, "block_public_policy": False,
               "ignore_public_acls": False, "restrict_public_buckets": False, "versioning_status": "Suspended",
               "logging_enabled": False, "has_lifecycle_expiration": False},
}
SG = {"resource_type": "AWSIpPermissionInbound", "resource_id": "sg-0abc", "resource_name": "bastion",
      "resource_address": "aws_security_group.bastion",
      "fields": {"resource_type": "AWSIpPermissionInbound", "ip_range": "0.0.0.0/0", "protocol": "tcp",
                 "fromport": 22, "toport": 22}}


def _patch(*ops, rule="dpdp.rule6_versioning"):
    return {"finding_id": "F-1", "resource_ref": "RESOURCE_1", "ops": list(ops), "rationale_ref": rule}


def _calls(compiled, key="boto3"):
    return [c["operation"] for c in compiled[key]]


def test_versioning_compiles_to_one_call_with_exact_rollback_target():
    out = C.compile_patch(_patch({"op": "set_attr", "attr": "versioning_status", "value": "Enabled"}), BUCKET)
    assert out["compilable"] and not out["disruptive"] and not out["requires_input"]
    assert _calls(out) == ["put_bucket_versioning"]
    assert out["boto3"][0]["params"]["VersioningConfiguration"]["Status"] == "Enabled"
    assert out["inverse_patch"]["ops"] == [{"op": "set_attr", "attr": "versioning_status", "value": "Suspended"}]
    assert C.auto_applicable(out) == (True, "compiled, non-disruptive, no open inputs")


def test_turning_encryption_on_never_compiles_to_algorithm_none():
    out = C.compile_patch(_patch({"op": "set_attr", "attr": "default_encryption", "value": True},
                                 rule="cis.s3_default_encryption"), BUCKET)
    alg = out["boto3"][0]["params"]["ServerSideEncryptionConfiguration"]["Rules"][0]["ApplyServerSideEncryptionByDefault"]
    assert alg["SSEAlgorithm"] == "AES256"
    assert out["terraform"][0]["after"] == "AES256"
    # rollback removes the default, which S3 replaces with its own SSE-S3: flagged as not byte-exact
    assert _calls(out, "rollback_boto3") == ["delete_bucket_encryption"] and out["inverse_exact"] is False


def test_kms_encryption_sets_bucket_key():
    out = C.compile_patch(_patch({"op": "set_attr", "attr": "default_encryption", "value": True},
                                 {"op": "set_attr", "attr": "encryption_algorithm", "value": "aws:kms"},
                                 rule="dpdp.rule6a"), BUCKET)
    rule = out["boto3"][0]["params"]["ServerSideEncryptionConfiguration"]["Rules"][0]
    assert rule["ApplyServerSideEncryptionByDefault"]["SSEAlgorithm"] == "aws:kms" and rule["BucketKeyEnabled"] is True


@pytest.mark.parametrize("ops", [
    [{"op": "set_attr", "attr": "versioning_status", "value": "Enabled"}],
    [{"op": "set_attr", "attr": a, "value": True} for a in C.PUBLIC_FLAGS],
    [{"op": "set_attr", "attr": "default_encryption", "value": True},
     {"op": "set_attr", "attr": "encryption_algorithm", "value": "aws:kms"}],
])
def test_inverse_round_trip_restores_every_field(ops):
    patch = _patch(*ops)
    before = BUCKET["fields"]
    after = C.apply_ops(before, patch)
    assert after != before
    assert C.apply_ops(after, C.invert(patch, before)) == before
    assert before == BUCKET["fields"], "apply_ops must not mutate its input"


def test_sg_restrict_authorizes_trusted_range_before_revoking_open_one():
    out = C.compile_patch(_patch({"op": "restrict_cidr", "attr": "ip_range", "value": "INTERNAL_CIDR"},
                                 rule="cis.sg_open_ingress"), SG)
    assert _calls(out) == ["authorize_security_group_ingress", "revoke_security_group_ingress"]
    assert out["boto3"][1]["params"]["IpPermissions"][0]["IpRanges"] == [{"CidrIp": "0.0.0.0/0"}]
    assert out["requires_input"] == ["<trusted-cidr>"]
    ok, why = C.auto_applicable(out)
    assert not ok and "operator input" in why
    assert _calls(out, "rollback_boto3") == ["authorize_security_group_ingress", "revoke_security_group_ingress"]


@pytest.mark.parametrize("op", ["add_policy_statement", "remove_policy_statement"])
def test_access_ops_never_compile_and_have_no_automatic_inverse(op):
    patch = _patch({"op": op, "statement_ref": "STMT_1"}, rule="cis.iam_no_full_admin")
    out = C.compile_patch(patch, {"resource_type": "AWSPolicyStatement", "resource_id": "stmt", "fields": {}})
    assert out["compilable"] is False
    assert C.auto_applicable(out)[0] is False
    with pytest.raises(C.CompileError):
        C.invert(patch, {})


def test_rds_encryption_is_disruptive_never_automatic():
    rds = {"resource_type": "AWSRDSInstance", "resource_id": "db-1", "resource_name": "kyc-db",
           "fields": {"storage_encrypted": False}}
    out = C.compile_patch(_patch({"op": "set_attr", "attr": "storage_encrypted", "value": True}, rule="dpdp.rule6a_rds"), rds)
    assert out["disruptive"] is True
    assert C.auto_applicable(out) == (False, "disruptive change (downtime or a new endpoint)")


def test_region_move_and_root_mfa_are_not_compilable():
    region = C.compile_patch(_patch({"op": "set_attr", "attr": "region", "value": "ap-south-1"}, rule="dpdp.rule15_region"),
                             {**BUCKET, "fields": {**BUCKET["fields"], "region": "us-east-1"}})
    assert region["compilable"] is False
    mfa = C.compile_patch(_patch({"op": "enable_feature", "attr": "account_mfa_enabled", "value": True},
                                 rule="dpdp.rule6_mfa"),
                          {"resource_type": "AWSAccount", "resource_id": "acct", "fields": {"account_mfa_enabled": False}})
    assert mfa["compilable"] is False


def test_escalate_only_patch_compiles_to_nothing():
    out = C.compile_patch(_patch({"op": "escalate", "reason": "needs a person"}), BUCKET)
    assert out["escalate_only"] and not out["compilable"] and out["boto3"] == []
    assert C.is_escalate_only(_patch({"op": "escalate", "reason": "x"}))


def test_compile_is_deterministic_and_patch_sha_tracks_the_patch():
    p = _patch({"op": "set_attr", "attr": "versioning_status", "value": "Enabled"})
    assert C.compile_patch(p, BUCKET) == C.compile_patch(p, BUCKET)
    q = _patch({"op": "set_attr", "attr": "logging_enabled", "value": True}, rule="dpdp.rule6_logging")
    assert C.compile_patch(p, BUCKET)["patch_sha"] != C.compile_patch(q, BUCKET)["patch_sha"]


def test_malformed_patch_raises():
    with pytest.raises(C.CompileError):
        C.compile_patch({"ops": []}, BUCKET)
