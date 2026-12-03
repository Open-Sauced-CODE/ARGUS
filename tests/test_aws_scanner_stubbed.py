"""Offline tests for the AWS scanner using real botocore clients with Stubber.

No network calls and no credentials: every AWS response is stubbed, and Stubber validates
each request and response against the real AWS API models.
"""

from __future__ import annotations

import datetime as dt
import json
from urllib.parse import quote

import boto3
import pytest
from botocore.stub import ANY, Stubber

import local_engine.scanners.aws_scanner as aws_mod
from local_engine.scanners.aws_scanner import (
    _account_mfa_enabled,
    _cloudtrail_logging,
    _guardduty_enabled,
    _iter,
    scan_aws_account,
)

REGION = "ap-south-1"
ACCOUNT = "111122223333"
NOW = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)


def _client(name: str, region: str = REGION):
    return boto3.session.Session(
        aws_access_key_id="AKIDEXAMPLE",
        aws_secret_access_key="secret",
        region_name=region,
    ).client(name, region_name=region)


def _user(name: str) -> dict:
    return {
        "Path": "/",
        "UserName": name,
        "UserId": f"AIDA{name.upper():0<16}"[:21],
        "Arn": f"arn:aws:iam::{ACCOUNT}:user/{name}",
        "CreateDate": NOW,
    }


# --------------------------------------------------------------------------- helpers


def test_iter_follows_every_page():
    iam = _client("iam")
    with Stubber(iam) as stub:
        stub.add_response("list_users", {"Users": [_user("alice")], "IsTruncated": True, "Marker": "m1"}, {})
        stub.add_response("list_users", {"Users": [_user("bob")], "IsTruncated": False}, {"Marker": "m1"})
        names = [u["UserName"] for u in _iter(iam, "list_users", "Users")]
        stub.assert_no_pending_responses()
    assert names == ["alice", "bob"]


@pytest.mark.parametrize("flag,expected", [(1, True), (0, False)])
def test_account_mfa_reads_get_account_summary(flag, expected):
    iam = _client("iam")
    with Stubber(iam) as stub:
        stub.add_response("get_account_summary", {"SummaryMap": {"AccountMFAEnabled": flag, "Users": 2}}, {})
        assert _account_mfa_enabled(iam) is expected


def test_account_mfa_unknown_when_access_denied():
    iam = _client("iam")
    with Stubber(iam) as stub:
        stub.add_client_error("get_account_summary", service_error_code="AccessDenied", http_status_code=403)
        assert _account_mfa_enabled(iam) is None


def _trail(name: str, home: str = REGION) -> dict:
    return {
        "Name": name,
        "TrailARN": f"arn:aws:cloudtrail:{home}:{ACCOUNT}:trail/{name}",
        "HomeRegion": home,
        "IsMultiRegionTrail": True,
    }


def test_cloudtrail_existing_but_stopped_trail_is_not_logging():
    ct = _client("cloudtrail")
    with Stubber(ct) as stub:
        stub.add_response("describe_trails", {"trailList": [_trail("org-trail")]}, {"includeShadowTrails": True})
        stub.add_response("get_trail_status", {"IsLogging": False}, {"Name": ANY})
        logging, summary = _cloudtrail_logging(None, ct, REGION, None)
    assert logging is False
    assert summary[0]["is_logging"] is False


def test_cloudtrail_logging_true_when_any_trail_logs():
    ct = _client("cloudtrail")
    with Stubber(ct) as stub:
        stub.add_response(
            "describe_trails", {"trailList": [_trail("stopped"), _trail("live")]}, {"includeShadowTrails": True}
        )
        stub.add_response("get_trail_status", {"IsLogging": False}, {"Name": ANY})
        stub.add_response("get_trail_status", {"IsLogging": True}, {"Name": ANY})
        logging, _ = _cloudtrail_logging(None, ct, REGION, None)
    assert logging is True


def test_cloudtrail_no_trails_is_not_logging():
    ct = _client("cloudtrail")
    with Stubber(ct) as stub:
        stub.add_response("describe_trails", {"trailList": []}, {"includeShadowTrails": True})
        assert _cloudtrail_logging(None, ct, REGION, None) == (False, [])


def test_guardduty_states():
    gd = _client("guardduty")
    with Stubber(gd) as stub:
        stub.add_response("list_detectors", {"DetectorIds": []}, {})
        assert _guardduty_enabled(gd) is False
    with Stubber(gd) as stub:
        stub.add_response("list_detectors", {"DetectorIds": ["d1"]}, {})
        stub.add_response(
            "get_detector",
            {"Status": "ENABLED", "ServiceRole": "arn:aws:iam::111122223333:role/gd"},
            {"DetectorId": "d1"},
        )
        assert _guardduty_enabled(gd) is True
    with Stubber(gd) as stub:
        stub.add_client_error("list_detectors", service_error_code="AccessDeniedException", http_status_code=403)
        assert _guardduty_enabled(gd) is None
    assert _guardduty_enabled(None) is None


# --------------------------------------------------------------------------- end to end


class _StubSession:
    """Minimal boto3-session stand-in that hands out pre-stubbed clients."""

    def __init__(self, clients: dict):
        self._clients = clients

    def client(self, name, **_kwargs):
        return self._clients[name]


def test_scan_paginates_and_reports_real_account_controls(monkeypatch):
    # iam_guard step zero is covered by its own tests; here we only exercise the resource scan.
    monkeypatch.setattr(aws_mod, "fetch_identity_policy_documents", lambda s: ("argus-audit", []))

    clients = {
        name: _client(name) for name in ("s3", "ec2", "iam", "rds", "cloudtrail", "guardduty", "sts", "lambda")
    }
    stubs = {name: Stubber(c) for name, c in clients.items()}

    stubs["sts"].add_response(
        "get_caller_identity",
        {"UserId": "AROAEXAMPLE", "Account": ACCOUNT, "Arn": f"arn:aws:sts::{ACCOUNT}:assumed-role/argus/x"},
        {},
    )
    stubs["s3"].add_response("list_buckets", {"Buckets": []}, None)
    stubs["ec2"].add_response("describe_security_groups", {"SecurityGroups": []}, None)
    stubs["ec2"].add_response("describe_instances", {"Reservations": []}, None)
    stubs["lambda"].add_response("list_functions", {"Functions": []}, None)

    # Two pages of IAM users: the second page used to be silently dropped.
    stubs["iam"].add_response("list_users", {"Users": [_user("alice")], "IsTruncated": True, "Marker": "m1"}, {})
    stubs["iam"].add_response("list_access_keys", {"AccessKeyMetadata": []}, {"UserName": "alice"})
    stubs["iam"].add_response("list_users", {"Users": [_user("bob")], "IsTruncated": False}, {"Marker": "m1"})
    stubs["iam"].add_response("list_access_keys", {"AccessKeyMetadata": []}, {"UserName": "bob"})
    stubs["iam"].add_response("list_roles", {"Roles": [], "IsTruncated": False}, {})
    stubs["iam"].add_response("list_instance_profiles", {"InstanceProfiles": [], "IsTruncated": False}, {})
    stubs["iam"].add_response("get_account_summary", {"SummaryMap": {"AccountMFAEnabled": 0}}, {})

    stubs["rds"].add_response("describe_db_instances", {"DBInstances": []}, {})
    stubs["cloudtrail"].add_response("describe_trails", {"trailList": [_trail("main")]}, {"includeShadowTrails": True})
    stubs["cloudtrail"].add_response("get_trail_status", {"IsLogging": False}, {"Name": ANY})
    stubs["guardduty"].add_response("list_detectors", {"DetectorIds": []}, {})

    for s in stubs.values():
        s.activate()
    try:
        res = scan_aws_account(session=_StubSession(clients), region=REGION, use_opa=False)
        for s in stubs.values():
            s.assert_no_pending_responses()
    finally:
        for s in stubs.values():
            s.deactivate()

    assert res["account_id"] == ACCOUNT
    assert {p["name"] for p in res["session"].principals} >= {"alice", "bob"}
    rule_ids = {f["rule_id"] for f in res["raw_findings"]}
    assert "dpdp.rule6_account_mfa" in rule_ids  # root MFA really off
    assert "dpdp.rule7_detection" in rule_ids  # trail exists but is not logging
    account = next(f for f in res["raw_findings"] if f["resource_type"] == "AWSAccount")
    assert account["attributes"]["account_mfa_enabled"] is False
    assert account["attributes"]["cloudtrail_enabled"] is False
    assert account["attributes"]["guardduty_enabled"] is False
    assert res["scan_warnings"] == []


# --------------------------------------------------------------------------- multi-region / multi-account
#
# Every client handed to the scanner is a real botocore client with an ACTIVE Stubber, so an
# unexpected call fails inside the stub (and becomes a scan warning) instead of reaching AWS.

PRIMARY = "ap-south-1"
SECOND = "us-east-1"
GLOBAL_SERVICES = ("sts", "s3", "iam", "cloudtrail")
REGIONAL_SERVICES = ("ec2", "rds", "lambda", "guardduty")


class _RegionalSession:
    """boto3-session stand-in returning pre-stubbed clients keyed by (service, region)."""

    def __init__(self, clients: dict):
        self._clients = clients

    def client(self, name, region_name=None, **_kwargs):
        return self._clients[(name, region_name)]


class _Account:
    def __init__(self, account: str, regions=(PRIMARY,)):
        self.account = account
        self.clients = {}
        for name in GLOBAL_SERVICES:
            self.clients[(name, regions[0])] = _client(name, regions[0])
        for rgn in regions:
            for name in REGIONAL_SERVICES:
                self.clients[(name, rgn)] = _client(name, rgn)
        self.stubs = {k: Stubber(c) for k, c in self.clients.items()}
        self.session = _RegionalSession(self.clients)

    def stub(self, name, region=PRIMARY):
        return self.stubs[(name, region)]

    def __enter__(self):
        for s in self.stubs.values():
            s.activate()
        return self

    def __exit__(self, *exc):
        for s in self.stubs.values():
            s.deactivate()

    def assert_all_consumed(self):
        for s in self.stubs.values():
            s.assert_no_pending_responses()

    def minimal(self, mfa=1, users=()):
        """Queue the smallest valid response set for a one-region account."""
        self.stub("sts").add_response(
            "get_caller_identity",
            {"UserId": "AROAEXAMPLE", "Account": self.account, "Arn": f"arn:aws:sts::{self.account}:assumed-role/argus/x"},
            {},
        )
        self.stub("s3").add_response("list_buckets", {"Buckets": []}, None)
        iam = self.stub("iam")
        iam.add_response("list_users", {"Users": [_user_in(self.account, u) for u in users], "IsTruncated": False}, {})
        for u in users:
            iam.add_response("list_access_keys", {"AccessKeyMetadata": []}, {"UserName": u})
        iam.add_response("list_roles", {"Roles": [], "IsTruncated": False}, {})
        iam.add_response("list_instance_profiles", {"InstanceProfiles": [], "IsTruncated": False}, {})
        iam.add_response("get_account_summary", {"SummaryMap": {"AccountMFAEnabled": mfa}}, {})
        self.stub("ec2").add_response("describe_security_groups", {"SecurityGroups": []}, None)
        self.stub("ec2").add_response("describe_instances", {"Reservations": []}, None)
        self.stub("rds").add_response("describe_db_instances", {"DBInstances": []}, {})
        self.stub("lambda").add_response("list_functions", {"Functions": []}, None)
        self.stub("cloudtrail").add_response("describe_trails", {"trailList": []}, {"includeShadowTrails": True})
        self.stub("guardduty").add_response("list_detectors", {"DetectorIds": []}, {})


def _user_in(account: str, name: str) -> dict:
    return {
        "Path": "/",
        "UserName": name,
        "UserId": f"AIDA{name.upper():0<16}"[:21],
        "Arn": f"arn:aws:iam::{account}:user/{name}",
        "CreateDate": NOW,
    }


def _encoded(doc: dict) -> str:
    # IAM returns policy documents as URL-encoded JSON strings on the wire.
    return quote(json.dumps(doc))


def _role(account: str, name: str, trust_service: str) -> dict:
    doc = {
        "Version": "2012-10-17",
        "Statement": [{"Effect": "Allow", "Principal": {"Service": trust_service}, "Action": "sts:AssumeRole"}],
    }
    return {
        "Path": "/",
        "RoleName": name,
        "RoleId": f"AROA{name.upper():0<16}"[:21],
        "Arn": f"arn:aws:iam::{account}:role/{name}",
        "CreateDate": NOW,
        "AssumeRolePolicyDocument": _encoded(doc),
    }


def _queue_multi_region_account(acct: "_Account", bucket: str, web_role: str, reports_role: str, profile_arn: str) -> None:
    acct.stub("sts").add_response(
        "get_caller_identity",
        {"UserId": "AROAEXAMPLE", "Account": ACCOUNT, "Arn": f"arn:aws:sts::{ACCOUNT}:assumed-role/argus/x"},
        {},
    )
    s3 = acct.stub("s3")
    s3.add_response("list_buckets", {"Buckets": [{"Name": bucket, "CreationDate": NOW}]}, None)
    s3.add_response("get_bucket_location", {"LocationConstraint": PRIMARY}, {"Bucket": bucket})
    s3.add_response(
        "get_bucket_encryption",
        {"ServerSideEncryptionConfiguration": {"Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "aws:kms"}}]}},
        {"Bucket": bucket},
    )
    s3.add_response(
        "get_public_access_block",
        {
            "PublicAccessBlockConfiguration": {
                "BlockPublicAcls": True,
                "IgnorePublicAcls": True,
                "BlockPublicPolicy": True,
                "RestrictPublicBuckets": True,
            }
        },
        {"Bucket": bucket},
    )
    s3.add_response("get_bucket_versioning", {"Status": "Enabled"}, {"Bucket": bucket})
    s3.add_response("get_bucket_logging", {"LoggingEnabled": {"TargetBucket": "logs", "TargetPrefix": "x/"}}, {"Bucket": bucket})
    s3.add_client_error(
        "get_bucket_lifecycle_configuration", service_error_code="NoSuchLifecycleConfiguration", http_status_code=404
    )
    s3.add_response("get_bucket_tagging", {"TagSet": [{"Key": "DataClassification", "Value": "Personal"}]}, {"Bucket": bucket})

    iam = acct.stub("iam")
    iam.add_response("list_users", {"Users": [], "IsTruncated": False}, {})
    iam.add_response(
        "list_roles",
        {
            "Roles": [_role(ACCOUNT, "web-role", "ec2.amazonaws.com"), _role(ACCOUNT, "reports-role", "lambda.amazonaws.com")],
            "IsTruncated": False,
        },
        {},
    )
    iam.add_response("list_attached_role_policies", {"AttachedPolicies": [], "IsTruncated": False}, {"RoleName": "web-role"})
    iam.add_response("list_role_policies", {"PolicyNames": ["read-ledger"], "IsTruncated": False}, {"RoleName": "web-role"})
    read_doc = {
        "Version": "2012-10-17",
        "Statement": [{"Effect": "Allow", "Action": "s3:GetObject", "Resource": f"arn:aws:s3:::{bucket}/*"}],
    }
    iam.add_response(
        "get_role_policy",
        {"RoleName": "web-role", "PolicyName": "read-ledger", "PolicyDocument": _encoded(read_doc)},
        {"RoleName": "web-role", "PolicyName": "read-ledger"},
    )
    iam.add_response("list_attached_role_policies", {"AttachedPolicies": [], "IsTruncated": False}, {"RoleName": "reports-role"})
    iam.add_response("list_role_policies", {"PolicyNames": [], "IsTruncated": False}, {"RoleName": "reports-role"})
    iam.add_response(
        "list_instance_profiles",
        {
            "InstanceProfiles": [
                {
                    "Path": "/",
                    "InstanceProfileName": "web-profile",
                    "InstanceProfileId": "AIPAWEBPROFILE0000001",
                    "Arn": profile_arn,
                    "CreateDate": NOW,
                    "Roles": [_role(ACCOUNT, "web-role", "ec2.amazonaws.com")],
                }
            ],
            "IsTruncated": False,
        },
        {},
    )
    iam.add_response("get_account_summary", {"SummaryMap": {"AccountMFAEnabled": 1}}, {})

    ec2 = acct.stub("ec2")
    ec2.add_response(
        "describe_security_groups",
        {
            "SecurityGroups": [
                {
                    "GroupId": "sg-0web",
                    "GroupName": "web",
                    "VpcId": "vpc-1",
                    "Description": "web",
                    "OwnerId": ACCOUNT,
                    "IpPermissions": [{"IpProtocol": "tcp", "FromPort": 22, "ToPort": 22, "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}],
                    "Tags": [{"Key": "DataClassification", "Value": "internal"}],
                }
            ]
        },
        None,
    )
    ec2.add_response(
        "describe_instances",
        {
            "Reservations": [
                {
                    "ReservationId": "r-1",
                    "Instances": [
                        {
                            "InstanceId": "i-0web",
                            "State": {"Code": 16, "Name": "running"},
                            "PublicIpAddress": "13.234.1.10",
                            "SecurityGroups": [{"GroupId": "sg-0web", "GroupName": "web"}],
                            "IamInstanceProfile": {"Arn": profile_arn, "Id": "AIPAWEBPROFILE0000001"},
                            "Tags": [{"Key": "Name", "Value": "web-1"}],
                        }
                    ],
                }
            ]
        },
        None,
    )
    acct.stub("ec2", SECOND).add_response("describe_security_groups", {"SecurityGroups": []}, None)
    acct.stub("ec2", SECOND).add_response("describe_instances", {"Reservations": []}, None)
    acct.stub("rds").add_response("describe_db_instances", {"DBInstances": []}, {})
    acct.stub("rds", SECOND).add_client_error("describe_db_instances", service_error_code="AccessDenied", http_status_code=403)

    lam = acct.stub("lambda")
    fn_arn = f"arn:aws:lambda:{PRIMARY}:{ACCOUNT}:function:reports"
    lam.add_response(
        "list_functions",
        {"Functions": [{"FunctionName": "reports", "FunctionArn": fn_arn, "Role": reports_role, "Runtime": "python3.12"}]},
        None,
    )
    lam.add_response(
        "get_function_url_config",
        {
            "FunctionUrl": "https://abc.lambda-url.ap-south-1.on.aws/",
            "FunctionArn": fn_arn,
            "AuthType": "NONE",
            "CreationTime": "2026-11-01T00:00:00Z",
            "LastModifiedTime": "2026-11-01T00:00:00Z",
        },
        {"FunctionName": "reports"},
    )
    acct.stub("lambda", SECOND).add_response("list_functions", {"Functions": []}, None)

    acct.stub("cloudtrail").add_response("describe_trails", {"trailList": [_trail("main")]}, {"includeShadowTrails": True})
    acct.stub("cloudtrail").add_response("get_trail_status", {"IsLogging": True}, {"Name": ANY})
    acct.stub("guardduty").add_response("list_detectors", {"DetectorIds": ["d1"]}, {})
    acct.stub("guardduty").add_response(
        "get_detector", {"Status": "ENABLED", "ServiceRole": "arn:aws:iam::111122223333:role/gd"}, {"DetectorId": "d1"}
    )
    acct.stub("guardduty", SECOND).add_response("list_detectors", {"DetectorIds": []}, {})


def test_multi_region_scan_ec2_lambda_lifecycle_tags_and_progress(monkeypatch):
    import networkx as nx

    from risk.attack_graph import build_attack_graph

    monkeypatch.setattr(aws_mod, "fetch_identity_policy_documents", lambda s: ("argus-audit", []))
    regions = (PRIMARY, SECOND)
    acct = _Account(ACCOUNT, regions)
    bucket = "acme-ledger-archive"  # no personal-data keyword: "personal" comes from the tag only
    web_role = f"arn:aws:iam::{ACCOUNT}:role/web-role"
    reports_role = f"arn:aws:iam::{ACCOUNT}:role/reports-role"
    profile_arn = f"arn:aws:iam::{ACCOUNT}:instance-profile/web-profile"
    _queue_multi_region_account(acct, bucket, web_role, reports_role, profile_arn)

    events = []
    with acct:
        res = scan_aws_account(
            session=acct.session,
            region=PRIMARY,
            regions=list(regions),
            use_opa=False,
            on_progress=lambda stage, p, counts: events.append((stage, p, dict(counts))),
        )
        acct.assert_all_consumed()

    assert res["regions"] == [PRIMARY, SECOND]
    assert res["account_ids"] == [ACCOUNT] and res["account_id"] == ACCOUNT
    assert res["target"] == f"aws://{ACCOUNT}/{PRIMARY}+{SECOND}"

    # A failure in one service/region is a warning, not a failed scan.
    assert any("RDS instances in us-east-1" in w for w in res["scan_warnings"])

    by_rule = {}
    for f in res["raw_findings"]:
        assert f["source"] == "live" and f["account_id"] == ACCOUNT
        by_rule.setdefault(f["rule_id"], []).append(f)
    # Rule 8: tagged personal-data bucket with no lifecycle configuration at all.
    lifecycle = by_rule["dpdp.rule8_lifecycle"]
    assert [f["resource_name"] for f in lifecycle] == [bucket]
    assert lifecycle[0]["region"] == PRIMARY
    assert lifecycle[0]["attributes"]["personal_data"] is True
    assert lifecycle[0]["attributes"]["has_lifecycle_expiration"] is False
    # GuardDuty is off in the second region only.
    detection = by_rule["dpdp.rule7_detection"]
    assert [f["resource_id"] for f in detection] == [f"{ACCOUNT}:{SECOND}"]
    assert detection[0]["region"] == SECOND

    rows = {}
    for r in res["resources"]:
        rows.setdefault(r["type"], []).append(r)
        assert r["source"] == "live" and r["account_id"] == ACCOUNT
    bucket_row = rows["aws_s3_bucket"][0]
    assert bucket_row["data_class"] == "personal" and bucket_row["node_id"] == f"arn:aws:s3:::{bucket}"
    assert bucket_row["details"]["lifecycle_expiration"] is False
    inst = rows["aws_instance"][0]
    assert inst["name"] == "web-1" and inst["region"] == PRIMARY
    assert inst["entry_node"] == web_role and inst["details"]["internet_exposed"] is True
    fn = rows["aws_lambda_function"][0]
    assert fn["entry_node"] == reports_role and fn["details"]["function_url_auth_type"] == "NONE"
    sg_row = rows["aws_security_group"][0]
    assert sg_row["node_id"] == "sg-0web" and sg_row["data_class"] == "internal"
    assert sg_row["resource_id"] == f"arn:aws:ec2:{PRIMARY}:{ACCOUNT}:security-group/sg-0web"

    # The frozen attack graph sees role -> inline policy -> statement -> bucket.
    G = build_attack_graph(res["session"])
    assert nx.has_path(G, web_role, f"arn:aws:s3:::{bucket}")
    assert G.nodes["sg-0web"]["kind"] == "sg"

    stages = [e[0] for e in events]
    assert stages[0] == "auth_check" and stages[-1] == "enumerate"
    assert set(stages) == {"auth_check", "enumerate"}
    assert events[-1][1] == 1.0 and events[-1][2]["resources"] == len(res["resources"])
    assert all(0.0 <= e[1] <= 1.0 for e in events)


def _bucket_settings_stub(stub, name: str, lifecycle) -> None:
    stub.add_response("list_buckets", {"Buckets": [{"Name": name}]}, None)
    stub.add_response("get_bucket_location", {"LocationConstraint": PRIMARY}, {"Bucket": name})
    stub.add_client_error(
        "get_bucket_encryption", service_error_code="ServerSideEncryptionConfigurationNotFoundError", http_status_code=404
    )
    stub.add_client_error(
        "get_public_access_block", service_error_code="NoSuchPublicAccessBlockConfiguration", http_status_code=404
    )
    stub.add_response("get_bucket_versioning", {}, {"Bucket": name})
    stub.add_response("get_bucket_logging", {}, {"Bucket": name})
    lifecycle(stub)
    stub.add_client_error("get_bucket_tagging", service_error_code="NoSuchTagSet", http_status_code=404)


def test_lifecycle_rule_with_expiration_clears_rule8():
    s3 = _client("s3")
    warnings = []
    acc = aws_mod._Acc(ACCOUNT, ACCOUNT, warnings.append)
    with Stubber(s3) as stub:
        _bucket_settings_stub(
            stub,
            "patient-files",
            lambda st: st.add_response(
                "get_bucket_lifecycle_configuration",
                {"Rules": [{"ID": "expire", "Status": "Enabled", "Filter": {"Prefix": ""}, "Expiration": {"Days": 365}}]},
                {"Bucket": "patient-files"},
            ),
        )
        aws_mod._scan_s3(acc, s3, PRIMARY, [PRIMARY])
        stub.assert_no_pending_responses()
    rego_res = acc.eval_items[0][0]
    assert rego_res["personal_data"] is True and rego_res["has_lifecycle_expiration"] is True
    deny, _warn = aws_mod._fallback_eval(rego_res)
    assert "dpdp.rule8_lifecycle" not in deny
    assert "dpdp.rule6a" in deny  # genuinely no default encryption
    assert warnings == []  # "not configured" errors are answers, not read failures


def test_lifecycle_unreadable_is_a_warning_not_a_finding():
    s3 = _client("s3")
    warnings = []
    acc = aws_mod._Acc(ACCOUNT, ACCOUNT, warnings.append)
    with Stubber(s3) as stub:
        _bucket_settings_stub(
            stub,
            "kyc-docs",
            lambda st: st.add_client_error(
                "get_bucket_lifecycle_configuration", service_error_code="AccessDenied", http_status_code=403
            ),
        )
        aws_mod._scan_s3(acc, s3, PRIMARY, [PRIMARY])
    rego_res = acc.eval_items[0][0]
    assert rego_res["_lifecycle_unknown"] is True
    assert "dpdp.rule8_lifecycle" not in aws_mod._fallback_eval(rego_res)[0]
    assert any("GetBucketLifecycleConfiguration (AccessDenied)" in w for w in warnings)


def test_multi_target_scan_merges_accounts_and_skips_failed_target(monkeypatch):
    a = _Account("111111111111")
    b = _Account("222222222222")
    a.minimal(mfa=0, users=("alice",))
    b.minimal(mfa=1, users=("bob",))
    sessions = {
        "arn:aws:iam::111111111111:role/ArgusScanner": a.session,
        "arn:aws:iam::222222222222:role/ArgusScanner": b.session,
    }
    seen_external_ids = []

    def fake_build(*, profile=None, role_arn=None, external_id=None, region=None, boto3_module=None):
        seen_external_ids.append(external_id)
        if role_arn not in sessions:
            raise RuntimeError("AccessDenied: not authorized to perform sts:AssumeRole")
        return sessions[role_arn]

    guarded = []

    def fake_guard(session):
        guarded.append(session)
        return ("argus-scanner", [])

    monkeypatch.setattr(aws_mod, "_build_boto_session", fake_build)
    monkeypatch.setattr(aws_mod, "fetch_identity_policy_documents", fake_guard)
    targets = [
        {"role_arn": "arn:aws:iam::111111111111:role/ArgusScanner", "external_id": "ext-1", "label": "prod"},
        {"role_arn": "arn:aws:iam::333333333333:role/ArgusScanner", "label": "broken"},
        {"role_arn": "arn:aws:iam::222222222222:role/ArgusScanner", "label": "staging"},
    ]
    with a, b:
        res = scan_aws_account(targets=targets, region=PRIMARY, use_opa=False)
        a.assert_all_consumed()
        b.assert_all_consumed()

    assert guarded == [a.session, b.session]  # iam_guard ran for every authenticated target
    assert seen_external_ids[0] == "ext-1"
    assert res["account_ids"] == ["111111111111", "222222222222"]
    assert res["account_id"] == "111111111111"
    assert [x["label"] for x in res["accounts"]] == ["prod", "staging"]
    assert any("broken" in w and "skipped" in w for w in res["scan_warnings"])
    assert {p["name"] for p in res["session"].principals} == {"alice", "bob"}
    mfa = [f for f in res["raw_findings"] if f["rule_id"] == "dpdp.rule6_account_mfa"]
    assert [f["account_id"] for f in mfa] == ["111111111111"]
    assert {r["account_id"] for r in res["resources"]} == {"111111111111", "222222222222"}
    # GuardDuty is off in both accounts: one finding per account, not de-duplicated away.
    gd = [f for f in res["raw_findings"] if f["rule_id"] == "dpdp.rule7_detection"]
    assert sorted(f["account_id"] for f in gd) == ["111111111111", "222222222222"]


def test_multi_target_iam_guard_blocks_before_any_resource_read(monkeypatch):
    a = _Account("111111111111")
    b = _Account("222222222222")
    a.stub("sts").add_response(
        "get_caller_identity",
        {"UserId": "AROA", "Account": "111111111111", "Arn": "arn:aws:sts::111111111111:assumed-role/argus/x"},
        {},
    )
    sessions = {"ok": a.session, "bad": b.session}
    monkeypatch.setattr(aws_mod, "_build_boto_session", lambda **kw: sessions[kw["role_arn"]])
    docs = {
        id(a.session): [],
        id(b.session): [{"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "s3:GetObject", "Resource": "*"}]}],
    }
    monkeypatch.setattr(aws_mod, "fetch_identity_policy_documents", lambda s: ("scanner", docs[id(s)]))
    with a, b:
        with pytest.raises(aws_mod.IamGuardBlockedError) as exc:
            scan_aws_account(targets=[{"role_arn": "ok"}, {"role_arn": "bad", "label": "bad"}], use_opa=False)
        # Only the caller identity of the clean target was read: no S3 / IAM / EC2 call for ANY target.
        a.assert_all_consumed()
        b.assert_all_consumed()
    assert "s3:GetObject" in exc.value.forbidden
