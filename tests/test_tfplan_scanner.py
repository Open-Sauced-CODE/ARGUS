"""Terraform plan (terraform show -json) scanner: same rules and graph rows as the HCL scanner."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import networkx as nx
import pytest

from local_engine.paths import find_opa_binary
from local_engine.scanners.tfplan_scanner import scan_terraform_plan
from risk.attack_graph import build_attack_graph

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DIR = REPO_ROOT / "testbeds" / "sample_tfplan"
SAMPLE_PLAN = SAMPLE_DIR / "plan.json"


def _by_rule(res):
    out = {}
    for f in res["raw_findings"]:
        out.setdefault(f["rule_id"], []).append(f)
    return out


def test_sample_plan_produces_findings_rows_and_graph():
    res = scan_terraform_plan(SAMPLE_PLAN, approved_regions=["ap-south-1"])

    assert res["source_type"] == "tfplan"
    assert res["target"] == str(SAMPLE_PLAN.resolve())
    assert str(SAMPLE_DIR / "main.tf") in res["files_scanned"]
    assert res["scan_warnings"] == [] or all("OPA" in w for w in res["scan_warnings"])

    rules = _by_rule(res)
    # Tagged DataClassification=personal bucket: lifecycle (Rule 8), logging and PAB gaps.
    assert [f["resource_address"] for f in rules["dpdp.rule8_lifecycle"]] == ["aws_s3_bucket.customer_records"]
    assert "aws_s3_bucket.customer_records" in {f["resource_address"] for f in rules["dpdp.rule6_public_exposure"]}
    # count instances are scanned separately with their own addresses.
    assert {"aws_s3_bucket.audit_logs[0]", "aws_s3_bucket.audit_logs[1]"} <= {
        f["resource_address"] for f in rules["dpdp.rule6a"]
    }
    assert [f["resource_address"] for f in rules["dpdp.rule6_sg_open_ingress"]] == ["aws_security_group.web"]
    assert [f["resource_address"] for f in rules["cis.iam_no_full_admin"]] == ["aws_iam_role_policy_attachment.reports_admin"]
    assert [f["resource_name"] for f in rules["dpdp.rule6a_rds"]] == ["acme-ledger-db"]
    # Encrypted (aws:kms) customer bucket must NOT be flagged for encryption.
    assert "acme-customer-records-prod" not in {f["resource_name"] for f in rules["dpdp.rule6a"]}

    for f in res["raw_findings"]:
        assert f["source"] == "iac"
        assert f["resource_address"]
        assert f["source_file"] == str(SAMPLE_DIR / "main.tf")
        assert f["plan_file"] == str(SAMPLE_PLAN.resolve())
        assert f["finding_id"].startswith("F-PLAN-")

    rows = {r["address"]: r for r in res["resources"]}
    assert rows["aws_s3_bucket.customer_records"]["data_class"] == "personal"
    assert rows["aws_s3_bucket.customer_records"]["node_id"] == "arn:aws:s3:::acme-customer-records-prod"
    assert rows["aws_db_instance.ledger"]["data_class"] == "confidential"
    assert all(r["source"] == "iac" and r["resource_id"] == r["address"] for r in res["resources"])
    web_role = "arn:aws:iam::local:role/acme-web-role"
    lambda_role = "arn:aws:iam::local:role/acme-reports-lambda-role"
    # Unknown-after-apply refs (vpc_security_group_ids, role arn) were resolved via configuration references.
    assert rows["aws_instance.web"]["entry_node"] == web_role
    assert rows["aws_instance.web"]["details"]["security_groups"] == ["sg-web"]
    assert rows["aws_lambda_function.reports"]["entry_node"] == lambda_role

    G = build_attack_graph(res["session"])
    assert nx.has_path(G, web_role, "arn:aws:s3:::acme-customer-records-prod")
    assert nx.has_path(G, lambda_role, "ADMIN_EQUIV")
    assert nx.has_path(G, "INTERNET", "sg-web")


def test_plan_findings_match_between_opa_and_builtin_mirror():
    if not find_opa_binary():
        pytest.skip("OPA binary not available")
    with_opa = scan_terraform_plan(SAMPLE_PLAN, approved_regions=["ap-south-1"])
    mirror = scan_terraform_plan(SAMPLE_PLAN, approved_regions=["ap-south-1"], use_opa=False)
    assert with_opa["opa_used"] is True and mirror["opa_used"] is False
    key = lambda r: sorted((f["resource_address"], f["rule_id"]) for f in r["raw_findings"])  # noqa: E731
    assert key(with_opa) == key(mirror)


def test_inline_plan_without_sources_renders_hcl_and_warns():
    plan = json.loads(SAMPLE_PLAN.read_text(encoding="utf-8"))
    res = scan_terraform_plan(plan, approved_regions=["ap-south-1"], use_opa=False)
    assert res["target"] == "terraform-plan.json (inline)"
    assert res["files_scanned"] == []
    assert any("source files" in w for w in res["scan_warnings"])
    assert all(f["source_file"] is None for f in res["raw_findings"])
    bucket = next(f for f in res["raw_findings"] if f["resource_address"] == "aws_s3_bucket.audit_logs[1]")
    assert bucket["hcl_before"].startswith("# aws_s3_bucket.audit_logs[1] (rendered from the Terraform plan)")
    assert 'resource "aws_s3_bucket" "audit_logs"' in bucket["hcl_before"]
    assert 'bucket = "acme-audit-logs-1"' in bucket["hcl_before"]
    assert "tags_all" not in bucket["hcl_before"]
    # Companion blocks keep their resolved references readable.
    pab = next(f for f in res["raw_findings"] if f["resource_address"] == "aws_s3_bucket.customer_records")
    assert "bucket = aws_s3_bucket.customer_records.id" in pab["hcl_before"]
    # Same findings whether or not the .tf files are on disk.
    on_disk = scan_terraform_plan(SAMPLE_PLAN, approved_regions=["ap-south-1"], use_opa=False)
    key = lambda r: sorted((f["resource_address"], f["rule_id"]) for f in r["raw_findings"])  # noqa: E731
    assert key(res) == key(on_disk)


def test_plan_deletes_modules_and_unknown_policies():
    plan = json.loads(SAMPLE_PLAN.read_text(encoding="utf-8"))
    plan = copy.deepcopy(plan)
    # A resource being destroyed is not part of the future state.
    for rc in plan["resource_changes"]:
        if rc["address"] == "aws_db_instance.ledger":
            rc["change"]["actions"] = ["delete"]
            rc["change"]["before"], rc["change"]["after"] = rc["change"]["after"], None
    # A module resource whose bucket name is known.
    plan["resource_changes"].append(
        {
            "address": "module.storage.aws_s3_bucket.this",
            "module_address": "module.storage",
            "mode": "managed",
            "type": "aws_s3_bucket",
            "name": "this",
            "provider_name": "registry.terraform.io/hashicorp/aws",
            "change": {
                "actions": ["create"],
                "before": None,
                "after": {"bucket": "acme-module-bucket", "tags": {"argus:crown-jewel": "true"}},
                "after_unknown": {"id": True, "arn": True},
            },
        }
    )
    # A policy whose JSON depends on another new resource is unknown at plan time.
    plan["resource_changes"].append(
        {
            "address": "aws_iam_policy.dynamic",
            "mode": "managed",
            "type": "aws_iam_policy",
            "name": "dynamic",
            "change": {
                "actions": ["create"],
                "before": None,
                "after": {"name": "acme-dynamic"},
                "after_unknown": {"policy": True, "arn": True, "id": True},
            },
        }
    )
    res = scan_terraform_plan(plan, approved_regions=["ap-south-1"], use_opa=False)
    addresses = {r["address"] for r in res["resources"]}
    assert "aws_db_instance.ledger" not in addresses
    assert "aws_db_instance.ledger" not in {f["resource_address"] for f in res["raw_findings"]}
    mod_row = next(r for r in res["resources"] if r["address"] == "module.storage.aws_s3_bucket.this")
    assert mod_row["name"] == "acme-module-bucket" and mod_row["tags"]["argus:crown-jewel"] == "true"
    assert "module.storage.aws_s3_bucket.this" in {f["resource_address"] for f in res["raw_findings"]}
    assert any("aws_iam_policy.dynamic" in w for w in res["scan_warnings"])


def test_plan_input_errors(tmp_path):
    with pytest.raises(FileNotFoundError):
        scan_terraform_plan(tmp_path / "missing.json")
    bad = tmp_path / "plan.json"
    bad.write_text("not json", encoding="utf-8")
    with pytest.raises(ValueError):
        scan_terraform_plan(bad)
    with pytest.raises(ValueError):
        scan_terraform_plan({"format_version": "1.2"})
