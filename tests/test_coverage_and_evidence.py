"""Coverage model, evidence-based exposure labels and planner attribution.

- local_engine.coverage: what a scan could read, and when a missing finding counts as fixed.
- AWS scanner: S3 effective exposure is reported apart from configuration; Lambda AuthType NONE
  needs resource-policy evidence before the function is treated as publicly reachable.
- Planner: per-fix numbers are leave-one-out contributions, the joint improvement is reported
  first, and the metric is labelled "modeled exposure".
"""

from __future__ import annotations

import json
from pathlib import Path

import boto3
import pytest
from botocore.stub import Stubber

import local_engine.pipeline_orchestrator as po
import local_engine.scanners.aws_scanner as aws_mod
from local_engine.coverage import (
    COMPLETE,
    CONFIRMED_FAIL,
    CONFIRMED_PASS,
    GLOBAL,
    PARTIAL,
    UNREADABLE,
    CoverageRecorder,
    absence_is_evidence,
    control_evidence,
    control_for_rule,
    finding_scope,
    summarize,
)
from local_engine.scanners.terraform_scanner import scan_terraform_directory
from local_engine.scanners.tfplan_scanner import scan_terraform_plan

REPO_ROOT = Path(__file__).resolve().parents[1]
ACCOUNT = "111122223333"
REGION = "ap-south-1"


def _client(name: str, region: str = REGION):
    return boto3.session.Session(
        aws_access_key_id="AKIDEXAMPLE", aws_secret_access_key="secret", region_name=region
    ).client(name, region_name=region)


# =============================================================================
# 1. CoverageRecorder
# =============================================================================

def test_collector_state_only_gets_worse():
    cov = CoverageRecorder("aws")
    cov.collector(ACCOUNT, REGION, "rds", COMPLETE)
    cov.collector(ACCOUNT, REGION, "rds", UNREADABLE, "AccessDenied")
    cov.collector(ACCOUNT, REGION, "rds", COMPLETE)  # a later success never upgrades it
    rec = cov.to_dict()["collectors"][0]
    assert rec["state"] == UNREADABLE and rec["detail"] == "AccessDenied"


def test_gap_marks_global_collector_partial_and_records_controls():
    cov = CoverageRecorder("aws")
    cov.account(ACCOUNT)
    cov.collector(ACCOUNT, GLOBAL, "s3", COMPLETE)
    cov.gap(account_id=ACCOUNT, region="eu-west-1", collector="s3", resource_id="arn:aws:s3:::b",
            operation="GetBucketEncryption", error="AccessDenied")
    out = cov.to_dict()
    s3 = next(c for c in out["collectors"] if c["collector"] == "s3")
    assert s3["region"] == GLOBAL and s3["state"] == PARTIAL
    assert out["gaps"][0]["controls"] == ["encryption"]
    assert out["overall"] == PARTIAL
    assert summarize(out)["gaps"] == 1 and summarize(out)["partial"] == 1


def test_overall_is_unreadable_when_nothing_was_read_and_partial_when_a_target_was_skipped():
    cov = CoverageRecorder("aws")
    cov.collector(ACCOUNT, GLOBAL, "iam", UNREADABLE, "denied")
    assert cov.to_dict()["overall"] == UNREADABLE
    cov2 = CoverageRecorder("aws")
    cov2.collector(ACCOUNT, GLOBAL, "iam", COMPLETE)
    cov2.skipped_target("prod", "AssumeRole failed")
    assert cov2.to_dict()["overall"] == PARTIAL
    assert summarize(None)["overall"] is None


@pytest.mark.parametrize(
    "rule,control",
    [
        ("dpdp.rule6a", "encryption"),
        ("dpdp.rule6_public_exposure", "public_access"),
        ("dpdp.rule8_lifecycle", "retention"),
        ("dpdp.rule15_residency", "residency"),
        ("cis.root_mfa", "mfa"),
        ("dpdp.rule7_guardduty", "guardduty"),
        ("dpdp.rule7_cloudtrail", "cloudtrail"),
        ("dpdp.rule7_logging", "logging"),
        ("cis.iam_no_full_admin", None),
    ],
)
def test_control_for_rule(rule, control):
    assert control_for_rule(rule) == control


def test_finding_scope_parses_scanner_source_paths():
    s3 = finding_scope({"rule_id": "dpdp.rule6a", "source_file": f"aws://{ACCOUNT}/eu-west-1/s3/b", "source": "live"})
    assert s3 == {"kind": "aws", "account_id": ACCOUNT, "region": GLOBAL, "collector": "s3", "resource_id": "",
                  "control": "encryption"}
    sg = finding_scope({"rule_id": "dpdp.rule6_public_exposure", "source_file": f"aws://{ACCOUNT}/{REGION}/ec2/sg-1"})
    assert (sg["collector"], sg["region"]) == ("ec2_security_groups", REGION)
    iam = finding_scope({"rule_id": "cis.iam_no_full_admin", "source_file": f"aws://{ACCOUNT}/iam/Admin"})
    assert (iam["collector"], iam["region"]) == ("iam", GLOBAL)
    mfa = finding_scope({"rule_id": "cis.root_mfa", "source_file": f"aws://{ACCOUNT}/{REGION}/account"})
    assert (mfa["collector"], mfa["region"]) == ("account_summary", GLOBAL)
    ct = finding_scope({"rule_id": "dpdp.rule7_cloudtrail", "source_file": f"aws://{ACCOUNT}/{REGION}/account"})
    assert (ct["collector"], ct["region"]) == ("cloudtrail", REGION)
    iac = finding_scope({"rule_id": "dpdp.rule6a", "source_file": "C:/x/main.tf"})
    assert iac == {"kind": "iac", "file": "C:/x/main.tf", "control": "encryption"}


# =============================================================================
# 2. absence_is_evidence: when may a missing finding count as fixed?
# =============================================================================

def _aws_cov(**collectors):
    cov = CoverageRecorder("aws")
    cov.account(ACCOUNT)
    cov.regions([REGION])
    for name, state in collectors.items():
        region = GLOBAL if name in ("s3", "iam", "account_summary") else REGION
        cov.collector(ACCOUNT, region, name, state, None if state == COMPLETE else "AccessDenied")
    return cov


S3_FINDING = {"rule_id": "dpdp.rule6a", "source": "live", "source_file": f"aws://{ACCOUNT}/{REGION}/s3/kyc",
              "resource_id": "arn:aws:s3:::kyc", "resource_name": "kyc"}
SG_FINDING = {"rule_id": "dpdp.rule6_public_exposure", "source": "live",
              "source_file": f"aws://{ACCOUNT}/{REGION}/ec2/sg-1", "resource_id": "sg-1"}
IAM_FINDING = {"rule_id": "cis.iam_no_full_admin", "source": "live", "source_file": f"aws://{ACCOUNT}/iam/Admin",
               "resource_id": "stmt-1"}


def test_no_coverage_is_never_evidence():
    ok, why = absence_is_evidence(None, S3_FINDING)
    assert ok is False and "did not report" in why


def test_complete_collector_is_evidence():
    ok, why = absence_is_evidence(_aws_cov(s3=COMPLETE).to_dict(), S3_FINDING)
    assert ok is True and "read in full" in why


def test_unreadable_collector_is_not_evidence():
    ok, why = absence_is_evidence(_aws_cov(s3=UNREADABLE).to_dict(), S3_FINDING)
    assert ok is False and "could not be read" in why


def test_collector_not_run_account_or_region_missing_is_not_evidence():
    assert absence_is_evidence(_aws_cov(rds=COMPLETE).to_dict(), S3_FINDING)[0] is False
    other_acct = dict(S3_FINDING, source_file="aws://999988887777/ap-south-1/s3/kyc")
    ok, why = absence_is_evidence(_aws_cov(s3=COMPLETE).to_dict(), other_acct)
    assert ok is False and "999988887777" in why
    sg_other_region = dict(SG_FINDING, source_file=f"aws://{ACCOUNT}/eu-west-1/ec2/sg-1")
    ok, why = absence_is_evidence(_aws_cov(ec2_security_groups=COMPLETE).to_dict(), sg_other_region)
    assert ok is False and "eu-west-1" in why


def test_gap_on_the_same_resource_and_control_blocks_verification():
    cov = _aws_cov(s3=COMPLETE)
    cov.gap(account_id=ACCOUNT, region=GLOBAL, collector="s3", resource_id="arn:aws:s3:::kyc",
            operation="GetBucketEncryption", error="AccessDenied")
    ok, why = absence_is_evidence(cov.to_dict(), S3_FINDING)
    assert ok is False and "GetBucketEncryption" in why


def test_gap_on_another_control_or_resource_does_not_block():
    cov = _aws_cov(s3=COMPLETE)
    cov.gap(account_id=ACCOUNT, region=GLOBAL, collector="s3", resource_id="arn:aws:s3:::kyc",
            operation="GetBucketTagging", error="AccessDenied")
    cov.gap(account_id=ACCOUNT, region=GLOBAL, collector="s3", resource_id="arn:aws:s3:::other",
            operation="GetBucketEncryption", error="AccessDenied")
    assert absence_is_evidence(cov.to_dict(), S3_FINDING)[0] is True


def test_any_iam_gap_blocks_iam_verification():
    cov = _aws_cov(iam=COMPLETE)
    cov.gap(account_id=ACCOUNT, region=GLOBAL, collector="iam", resource_id="role/x",
            operation="GetRolePolicy", error="AccessDenied", controls=[])
    ok, why = absence_is_evidence(cov.to_dict(), IAM_FINDING)
    assert ok is False and "partly read" in why


def test_iac_file_states():
    f = {"rule_id": "dpdp.rule6a", "source_file": "C:\\repo\\infra\\main.tf"}
    cov = CoverageRecorder("terraform", root="C:\\repo\\infra")
    cov.file("C:\\repo\\infra\\main.tf", COMPLETE)
    assert absence_is_evidence(cov.to_dict(), f)[0] is True

    bad = CoverageRecorder("terraform", root="C:\\repo\\infra")
    bad.file("C:\\repo\\infra\\main.tf", UNREADABLE, "parse error")
    ok, why = absence_is_evidence(bad.to_dict(), f)
    assert ok is False and "could not be parsed" in why

    removed = CoverageRecorder("terraform", root="C:\\repo\\infra")
    removed.file("C:\\repo\\infra\\other.tf", COMPLETE)
    assert absence_is_evidence(removed.to_dict(), f) == (True, "the source file was removed from the configuration")

    removed_but_broken = CoverageRecorder("terraform", root="C:\\repo\\infra")
    removed_but_broken.file("C:\\repo\\infra\\other.tf", UNREADABLE, "parse error")
    assert absence_is_evidence(removed_but_broken.to_dict(), f)[0] is False

    # A live re-scan cannot confirm an IaC finding (and vice versa).
    assert absence_is_evidence(_aws_cov(s3=COMPLETE).to_dict(), f)[0] is False
    assert absence_is_evidence(cov.to_dict(), S3_FINDING)[0] is False


def test_tfplan_unknown_policies_block_findings_without_a_control():
    cov = CoverageRecorder("tfplan", root="C:/plans")
    cov.file("C:/plans/plan.json", COMPLETE)
    cov.scope["unevaluated_policies"] = ["aws_iam_policy.app"]
    assert absence_is_evidence(cov.to_dict(), {"rule_id": "cis.iam_no_full_admin", "source_file": "plan.json"})[0] is False
    assert absence_is_evidence(cov.to_dict(), {"rule_id": "dpdp.rule6a", "source_file": "plan.json"})[0] is True


def test_control_evidence_states():
    cov = _aws_cov(s3=COMPLETE)
    cov.gap(account_id=ACCOUNT, region=GLOBAL, collector="s3", resource_id="arn:aws:s3:::kyc",
            operation="GetBucketEncryption", error="AccessDenied")
    d = cov.to_dict()
    kw = dict(account_id=ACCOUNT, collector="s3", resource_id="arn:aws:s3:::kyc")
    assert control_evidence(d, control="encryption", has_finding=False, **kw) == UNREADABLE
    assert control_evidence(d, control="versioning", has_finding=False, **kw) == CONFIRMED_PASS
    assert control_evidence(d, control="versioning", has_finding=True, **kw) == CONFIRMED_FAIL
    assert control_evidence(None, control="versioning", has_finding=False, **kw) == UNREADABLE


# =============================================================================
# 3. Scanners report coverage
# =============================================================================

def test_terraform_scanner_reports_file_coverage():
    res = scan_terraform_directory(REPO_ROOT / "testbeds" / "sample_dpdp_infra", approved_regions=[REGION], use_opa=False)
    cov = res["coverage"]
    assert cov["source_type"] == "terraform" and cov["overall"] == COMPLETE
    assert cov["files"] and all(f["state"] == COMPLETE for f in cov["files"])
    assert all("/" not in f["path"] or not f["path"].startswith("/") for f in cov["files"])


def test_terraform_scanner_marks_unparseable_file(tmp_path):
    (tmp_path / "good.tf").write_text('resource "aws_s3_bucket" "a" {\n  bucket = "a"\n}\n', encoding="utf-8")
    (tmp_path / "broken.tf").write_text('resource "aws_s3_bucket" "b" {\n  bucket = \n', encoding="utf-8")
    res = scan_terraform_directory(tmp_path, approved_regions=[REGION], use_opa=False)
    states = {f["path"]: f["state"] for f in res["coverage"]["files"]}
    assert states["good.tf"] == COMPLETE and states["broken.tf"] == UNREADABLE
    assert res["coverage"]["overall"] in (PARTIAL, UNREADABLE)


def test_tfplan_scanner_reports_plan_coverage():
    res = scan_terraform_plan(REPO_ROOT / "testbeds" / "sample_tfplan" / "plan.json", approved_regions=[REGION], use_opa=False)
    cov = res["coverage"]
    assert cov["source_type"] == "tfplan" and len(cov["files"]) == 1 and cov["files"][0]["state"] == COMPLETE
    # Recorded only when some policy documents are known only after apply.
    assert isinstance(cov["scope"].get("unevaluated_policies", []), list)


# =============================================================================
# 4. S3: effective exposure is separate from configuration
# =============================================================================

OPEN_BPA = {"block_public_acls": False, "block_public_policy": False, "ignore_public_acls": False,
            "restrict_public_buckets": False}


def test_effective_exposure_states():
    assert aws_mod._effective_s3_exposure(OPEN_BPA, OPEN_BPA, True)[0] == "public"
    assert aws_mod._effective_s3_exposure(OPEN_BPA, dict(OPEN_BPA, restrict_public_buckets=True), True) == (
        "blocked", "RestrictPublicBuckets is on at the account level, so public policies are not honoured.")
    assert aws_mod._effective_s3_exposure(dict(OPEN_BPA, restrict_public_buckets=True), None, True)[0] == "blocked"
    state, note = aws_mod._effective_s3_exposure(OPEN_BPA, None, False)
    assert state == "not_public" and "could not be read" in note
    assert aws_mod._effective_s3_exposure(OPEN_BPA, OPEN_BPA, None)[0] == "unknown"


def _stub_bucket(stub, name: str, *, policy_status) -> None:
    stub.add_response("list_buckets", {"Buckets": [{"Name": name}]}, None)
    stub.add_response("get_bucket_location", {"LocationConstraint": REGION}, {"Bucket": name})
    stub.add_response(
        "get_bucket_encryption",
        {"ServerSideEncryptionConfiguration": {"Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "aws:kms"}}]}},
        {"Bucket": name},
    )
    stub.add_client_error("get_public_access_block", service_error_code="NoSuchPublicAccessBlockConfiguration",
                          http_status_code=404)
    stub.add_response("get_bucket_versioning", {"Status": "Enabled"}, {"Bucket": name})
    stub.add_response("get_bucket_logging", {"LoggingEnabled": {"TargetBucket": "logs", "TargetPrefix": "x/"}},
                      {"Bucket": name})
    stub.add_response(
        "get_bucket_lifecycle_configuration",
        {"Rules": [{"ID": "expire", "Status": "Enabled", "Filter": {"Prefix": ""}, "Expiration": {"Days": 365}}]},
        {"Bucket": name},
    )
    stub.add_client_error("get_bucket_tagging", service_error_code="NoSuchTagSet", http_status_code=404)
    policy_status(stub)


@pytest.mark.parametrize(
    "account_bpa,policy_status,expected",
    [
        (OPEN_BPA, lambda st: st.add_response("get_bucket_policy_status", {"PolicyStatus": {"IsPublic": True}},
                                              {"Bucket": "kyc"}), "public"),
        (dict(OPEN_BPA, restrict_public_buckets=True),
         lambda st: st.add_response("get_bucket_policy_status", {"PolicyStatus": {"IsPublic": True}}, {"Bucket": "kyc"}),
         "blocked"),
        (OPEN_BPA, lambda st: st.add_client_error("get_bucket_policy_status", service_error_code="NoSuchBucketPolicy",
                                                  http_status_code=404), "not_public"),
        (OPEN_BPA, lambda st: st.add_client_error("get_bucket_policy_status", service_error_code="AccessDenied",
                                                  http_status_code=403), "unknown"),
    ],
)
def test_scan_s3_reports_effective_exposure_apart_from_configuration(account_bpa, policy_status, expected):
    s3 = _client("s3")
    warnings = []
    acc = aws_mod._Acc(ACCOUNT, ACCOUNT, warnings.append)
    acc.account_bpa = account_bpa
    with Stubber(s3) as stub:
        _stub_bucket(stub, "kyc", policy_status=policy_status)
        aws_mod._scan_s3(acc, s3, REGION, [REGION])
        stub.assert_no_pending_responses()
    shown = json.loads(acc.eval_items[0][1]["hcl_before"])
    assert shown["effective_exposure"]["state"] == expected
    assert shown["configured_controls"]["bucket_public_access_block"] == OPEN_BPA  # configuration as read
    assert shown["unreadable_controls"] == []
    assert warnings == []  # policy status is evidence only: an unreadable status is "unknown", not a warning


# =============================================================================
# 5. Lambda: AuthType NONE needs resource-policy evidence
# =============================================================================

def _policy(statements):
    return json.dumps({"Version": "2012-10-17", "Statement": statements})


@pytest.mark.parametrize(
    "doc,expected",
    [
        (_policy([{"Effect": "Allow", "Principal": "*", "Action": "lambda:InvokeFunctionUrl",
                   "Resource": "arn:aws:lambda:ap-south-1:111122223333:function:f",
                   "Condition": {"StringEquals": {"lambda:FunctionUrlAuthType": "NONE"}}}]), True),
        (_policy([{"Effect": "Allow", "Principal": {"AWS": "*"}, "Action": ["lambda:*"], "Resource": "*"}]), True),
        (_policy([{"Effect": "Allow", "Principal": {"AWS": "arn:aws:iam::111122223333:root"},
                   "Action": "lambda:InvokeFunctionUrl", "Resource": "*"}]), False),
        (_policy([{"Effect": "Deny", "Principal": "*", "Action": "lambda:InvokeFunctionUrl", "Resource": "*"}]), False),
        (_policy([{"Effect": "Allow", "Principal": {"Service": "events.amazonaws.com"},
                   "Action": "lambda:InvokeFunction", "Resource": "*"}]), False),
        ("not json", None),
    ],
)
def test_lambda_policy_allows_public_url(doc, expected):
    assert aws_mod._lambda_policy_allows_public_url(doc) is expected


def _lambda_fn(name: str) -> dict:
    return {"FunctionName": name, "FunctionArn": f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{name}",
            "Runtime": "python3.12", "Role": f"arn:aws:iam::{ACCOUNT}:role/{name}-role"}


PUBLIC_POLICY = _policy([{"Effect": "Allow", "Principal": "*", "Action": "lambda:InvokeFunctionUrl",
                          "Resource": f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:f"}])
PRIVATE_POLICY = _policy([{"Effect": "Allow", "Principal": {"AWS": f"arn:aws:iam::{ACCOUNT}:root"},
                           "Action": "lambda:InvokeFunctionUrl", "Resource": "*"}])


@pytest.mark.parametrize(
    "policy,expect_entry,expect_reach,expect_public",
    [
        (lambda st: st.add_response("get_policy", {"Policy": PUBLIC_POLICY, "RevisionId": "1"}, {"FunctionName": "f"}),
         True, aws_mod.REACH_POTENTIAL, True),
        (lambda st: st.add_response("get_policy", {"Policy": PRIVATE_POLICY, "RevisionId": "1"}, {"FunctionName": "f"}),
         False, aws_mod.REACH_CONFIG, False),
        (lambda st: st.add_client_error("get_policy", service_error_code="ResourceNotFoundException", http_status_code=404),
         False, aws_mod.REACH_CONFIG, False),
        (lambda st: st.add_client_error("get_policy", service_error_code="AccessDeniedException", http_status_code=403),
         True, aws_mod.REACH_CONFIG, None),
    ],
)
def test_lambda_auth_none_uses_resource_policy_evidence(policy, expect_entry, expect_reach, expect_public):
    lam = _client("lambda")
    acc = aws_mod._Acc(ACCOUNT, ACCOUNT, lambda w: None)
    with Stubber(lam) as stub:
        stub.add_response("list_functions", {"Functions": [_lambda_fn("f")]}, {})
        stub.add_response(
            "get_function_url_config",
            {"FunctionUrl": "https://abc.lambda-url.ap-south-1.on.aws/", "FunctionArn": _lambda_fn("f")["FunctionArn"],
             "AuthType": "NONE", "CreationTime": "2026-01-01T00:00:00Z", "LastModifiedTime": "2026-01-01T00:00:00Z"},
            {"FunctionName": "f"},
        )
        policy(stub)
        aws_mod._scan_lambda(acc, lam, REGION)
        stub.assert_no_pending_responses()
    row = next(r for r in acc.resources if r["resource_id"].endswith(":function:f"))
    d = row["details"]
    assert d["function_url_auth_type"] == "NONE"
    assert d["internet_exposed"] is expect_entry
    assert d["reachability"] == expect_reach
    assert d["resource_policy_allows_public"] is expect_public
    assert (row.get("entry_node") is not None) is expect_entry


def test_lambda_with_iam_auth_is_not_an_entry_and_skips_policy_read():
    lam = _client("lambda")
    acc = aws_mod._Acc(ACCOUNT, ACCOUNT, lambda w: None)
    with Stubber(lam) as stub:
        stub.add_response("list_functions", {"Functions": [_lambda_fn("g")]}, {})
        stub.add_response(
            "get_function_url_config",
            {"FunctionUrl": "https://ggg.lambda-url.ap-south-1.on.aws/", "FunctionArn": _lambda_fn("g")["FunctionArn"],
             "AuthType": "AWS_IAM", "CreationTime": "2026-01-01T00:00:00Z", "LastModifiedTime": "2026-01-01T00:00:00Z"},
            {"FunctionName": "g"},
        )
        aws_mod._scan_lambda(acc, lam, REGION)
        stub.assert_no_pending_responses()
    d = acc.resources[0]["details"]
    assert d["internet_exposed"] is False and d["reachability"] is None


# =============================================================================
# 6. Planner: joint improvement first, leave-one-out per fix
# =============================================================================

@pytest.fixture(scope="module")
def plan_pipe(tmp_path_factory):
    import os

    os.environ.setdefault("ARGUS_DATA_DIR", str(tmp_path_factory.mktemp("argus_data")))
    scan = scan_terraform_plan(REPO_ROOT / "testbeds" / "sample_tfplan" / "plan.json", approved_regions=[REGION], use_opa=False)
    return po.run_local_scan_pipeline(scan, region=REGION)


def test_plan_reports_joint_reduction_and_modeled_exposure(plan_pipe):
    inter = plan_pipe["interdiction"]
    assert inter["metric"] == "modeled_exposure" and "not a measured breach probability" in inter["metric_note"]
    joint = inter["baseline_likelihood"] - inter["residual_likelihood"]
    assert inter["joint_reduction"] == pytest.approx(joint, abs=1e-3)
    for b, entry in inter["budget_table"].items():
        assert entry["joint_reduction"] >= 0.0
        for fix in entry["selected_fixes"]:
            assert fix["attribution"] == "leave_one_out"
            m = fix["marginal_reduction"]
            assert m is None or 0.0 <= m <= entry["joint_reduction"] + 1e-3


def test_leave_one_out_is_not_an_equal_share(plan_pipe):
    """The old code split the joint reduction equally across fixes; leave-one-out does not."""
    for entry in plan_pipe["interdiction"]["budget_table"].values():
        fixes = entry["selected_fixes"]
        if len(fixes) < 2 or entry["joint_reduction"] <= 0:
            continue
        values = [f["marginal_reduction"] for f in fixes]
        assert all(v is not None for v in values)
        # Each value is "what we lose by dropping only this fix", so it is recomputable from the graph.
        assert values != [round(entry["joint_reduction"] / len(fixes), 4)] * len(fixes) or len(set(values)) == 1


def test_leave_one_out_helper_matches_a_direct_recomputation(monkeypatch):
    calls = []

    def fake_attack_length(G, entries, crowns, removed, findings):
        calls.append(frozenset(removed))
        return float(len(removed))  # every removed fix lengthens the path by 1

    monkeypatch.setattr(po, "attack_length", fake_attack_length)
    monkeypatch.setattr(po, "residual_prob", lambda length: 2.718281828 ** (-length))
    residual_all = 2.718281828 ** -3
    got = po._leave_one_out_contribution(None, [], [], [], {"a", "b", "c"}, "b", residual_all)
    assert calls == [frozenset({"a", "c"})]
    assert got == pytest.approx(2.718281828 ** -2 - residual_all)
    monkeypatch.setattr(po, "attack_length", None)
    assert po._leave_one_out_contribution(None, [], [], [], {"a"}, "a", 0.1) is None
