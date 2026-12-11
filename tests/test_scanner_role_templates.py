"""The scanner role grants exactly the AWS calls ARGUS makes, and nothing that reads data.

Checks, without AWS:
  * every boto3 call in the scanner and iam_guard maps to an action in the allowlist;
  * the allowlist has no action the scanner does not use (least privilege);
  * iam_guard passes the allowlist (no forbidden or watch-list action);
  * the role template, the StackSet template and argus-scanner-policy.json agree.
"""

import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, Set

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from privacy.iam_guard import (  # noqa: E402
    FORBIDDEN_ACTIONS,
    find_forbidden_permissions,
    find_watchlist_permissions,
)

DEPLOY = REPO_ROOT / "deploy" / "aws"
SOURCES = [REPO_ROOT / "local_engine" / "scanners" / "aws_scanner.py", REPO_ROOT / "privacy" / "iam_guard.py"]

# Client variable name in the source -> IAM service prefix.
CLIENT_SERVICE = {
    "iam": "iam",
    "s3": "s3",
    "s3control": "s3control",
    "ec2": "ec2",
    "rds": "rds",
    "lam": "lambda",
    "ct": "cloudtrail",
    "client": "cloudtrail",  # the per-home-region CloudTrail client in _cloudtrail_status
    "gd": "guardduty",
    "sts": "sts",
}

# boto3 operations whose IAM action name is not the CamelCase of the method name.
ACTION_OVERRIDES = {
    ("s3", "list_buckets"): "s3:ListAllMyBuckets",
    ("s3", "get_bucket_encryption"): "s3:GetEncryptionConfiguration",
    ("s3", "get_public_access_block"): "s3:GetBucketPublicAccessBlock",
    ("s3", "get_bucket_lifecycle_configuration"): "s3:GetLifecycleConfiguration",
    ("s3control", "get_public_access_block"): "s3:GetAccountPublicAccessBlock",
    ("rds", "describe_db_snapshots"): "rds:DescribeDBSnapshots",
    ("rds", "describe_db_cluster_snapshots"): "rds:DescribeDBClusterSnapshots",
    ("rds", "describe_db_instances"): "rds:DescribeDBInstances",
    ("sts", "get_caller_identity"): None,  # needs no permission and cannot be denied
}

_DIRECT = re.compile(r"\b(\w+)\.((?:get|list|describe)_\w+)\(")
_PAGED = re.compile(r"\b_(?:iter|paged)\(\s*(\w+),\s*\"(\w+)\"")


def _camel(method: str) -> str:
    return "".join(part.capitalize() for part in method.split("_"))


def _scanner_actions() -> Set[str]:
    actions: Set[str] = set()
    for src in SOURCES:
        text = src.read_text(encoding="utf-8")
        calls = set(_DIRECT.findall(text)) | set(_PAGED.findall(text))
        for var, method in calls:
            if method == "get_paginator":
                continue
            if var not in CLIENT_SERVICE:
                # Not an AWS client (e.g. dict.get_...); only flag names that look like clients.
                if var in {"os", "self", "re", "json", "Path", "time"}:
                    continue
                pytest.fail(f"{src.name}: unknown client variable {var!r} calling {method}; add it to CLIENT_SERVICE")
            service = CLIENT_SERVICE[var]
            key = (service, method)
            if key in ACTION_OVERRIDES:
                if ACTION_OVERRIDES[key]:
                    actions.add(ACTION_OVERRIDES[key])
                continue
            actions.add(f"{service}:{_camel(method)}")
    return actions


class _CfnLoader(yaml.SafeLoader):
    pass


def _cfn_tag(loader, tag_suffix, node):
    if isinstance(node, yaml.ScalarNode):
        value: Any = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node, deep=True)
    else:
        value = loader.construct_mapping(node, deep=True)
    return {"Ref" if tag_suffix == "Ref" else f"Fn::{tag_suffix}": value}


_CfnLoader.add_multi_constructor("!", _cfn_tag)


def _template_policy(name: str) -> Dict[str, Any]:
    tpl = yaml.load((DEPLOY / name).read_text(encoding="utf-8"), Loader=_CfnLoader)
    policies = tpl["Resources"]["ArgusScannerRole"]["Properties"]["Policies"]
    return next(p for p in policies if p["PolicyName"] == "ArgusScannerReadOnly")["PolicyDocument"]


def _policy_json() -> Dict[str, Any]:
    return json.loads((DEPLOY / "argus-scanner-policy.json").read_text(encoding="utf-8"))


def _allow_actions(doc: Dict[str, Any]) -> Set[str]:
    return {a for st in doc["Statement"] if st["Effect"] == "Allow" for a in st["Action"]}


def test_allowlist_covers_every_scanner_call_and_nothing_else():
    used = _scanner_actions()
    allowed = _allow_actions(_policy_json())
    assert used, "no AWS calls found: the extraction regex is broken"
    missing = used - allowed
    unused = allowed - used
    assert not missing, f"scanner calls not in the allowlist (scan would fail with AccessDenied): {sorted(missing)}"
    assert not unused, f"allowlist grants actions the scanner never calls: {sorted(unused)}"


def test_allowlist_passes_iam_guard():
    doc = _policy_json()
    assert find_forbidden_permissions([doc]) == []
    assert find_watchlist_permissions([doc]) == []
    deny = next(st for st in doc["Statement"] if st["Effect"] == "Deny")
    assert set(deny["Action"]) == set(FORBIDDEN_ACTIONS)


@pytest.mark.parametrize("template", ["argus-scanner-role.yaml", "argus-scanner-stackset.yaml"])
def test_templates_match_the_policy_file(template):
    assert _template_policy(template) == _policy_json()


def test_templates_are_tracked_not_ignored():
    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "aws/" not in [line.strip() for line in gitignore], "a bare aws/ pattern hides deploy/aws from git"
