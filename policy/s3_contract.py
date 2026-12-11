"""Reviewed public-access-block contract. The pinned policy is checked before use."""

import hashlib
from pathlib import Path

RULE = "cis.s3_public_access_block"
RESOURCE_TYPE = "AWSS3Bucket"
POLICY_PATH = Path("generic/cis_s3_public_access_block.rego")
FLAGS = ("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets")
READ = "GetPublicAccessBlock"
VERSION = "s3-public-block/1"
POLICY_SHA256 = "92eba66801e327a1dbadf5b7cadaa9c5c0d2c9ce1b887d6969379104d0f0caf9"


def check_policy(policy_dir):
    source = (Path(policy_dir) / POLICY_PATH).read_text(encoding="utf-8")
    actual = hashlib.sha256(source.encode("utf-8")).hexdigest()
    if actual != POLICY_SHA256:
        raise ValueError("The S3 rule changed. Review and rebuild its disclosure and verification contract.")


def permits_patch(record, patch):
    fields = record.get("fields") or {}
    ops = patch.get("ops") or []
    return (record.get("finding_id") == patch.get("finding_id")
            and bool(record.get("resource_ref")) and record["resource_ref"] == patch.get("resource_ref")
            and fields.get("resource_type") == RESOURCE_TYPE and bool(ops)
            and all(isinstance(op, dict) and op.get("op") == "set_attr"
                    and op.get("attr") in FLAGS and op.get("value") is True for op in ops))
