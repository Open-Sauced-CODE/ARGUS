"""Fixture-only enterprise checks through the scanner, local HTTP API and SQLite."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import sqlite3

import pytest

from local_engine.advisory import AdvisoryStore, assess_assets
from local_engine.coverage import absence_is_evidence
from local_engine.review import proposal_digest
from local_engine.scanners import aws_scanner as aws
from backend.api_server import carry_over_findings
from local_engine import s3_contract
from test_scan_jobs_api import local_server, fake_engine, _request


def asset(kind="aws_s3_bucket", resource_id="arn:aws:s3:::example"):
    return {"type": kind, "resource_id": resource_id, "source": "live", "name": "example",
            "account_id": "111122223333", "region": "ap-south-1",
            "details": {"creation_time": "2026-01-01", "effective_exposure": "public"}}


def observation(src="macie", value="pii", scope="sample", **changes):
    now = datetime.now(timezone.utc)
    return dict({"source": src, "value": value, "inspection_scope": scope,
                 "record_id": "source-1", "revision": 1, "observed_at": (now-timedelta(hours=2)).isoformat(),
                 "expires_at": (now+timedelta(days=1)).isoformat(),
                 "retain_until": (now+timedelta(days=30)).isoformat(),
                 "account_id": asset()["account_id"], "region": asset()["region"], "resource_id": asset()["resource_id"]},
                **changes)


def test_transactional_immutable_scoped_observations(tmp_path):
    path = tmp_path/"state.sqlite"
    store = AdvisoryStore(path)
    row = observation()
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: store.import_records("tenant", [asset()], [row]), range(8)))
    assert sum(r["inserted"] for r in results) == 1
    assert store.latest("other") == {}
    with pytest.raises(ValueError, match="different metadata"):
        store.import_records("tenant", [asset()], [dict(row, record_id="new"), dict(row, value="personal")])
    saved = list(AdvisoryStore(path).latest("tenant").values())[0]
    assert len(saved) == 1 and saved[0]["value"] == "pii"
    assert saved[0]["record_id"] != "source-1"
    with pytest.raises(ValueError):
        store.import_records("tenant", [asset()], [dict(row, object_key="customer-name")])
    with pytest.raises(ValueError):
        store.import_records("tenant", [asset()], [dict(row, account_id="999988887777")])
    store.import_records("tenant", [asset()], [dict(row, revision=3, value="sensitive"), dict(row, revision=2)])
    assert list(store.latest("tenant").values())[0][0]["revision"] == 3
    other = dict(asset(), details={"creation_time": "2026-02-01"})
    assert assess_assets([other], store.latest("tenant"))[0]["classifications"] == []


def test_advisory_http_replay(local_server, fake_engine):
    base, _ = local_server
    fake_engine.inventory = [asset()]
    assert _request(f"{base}/api/scan/aws", "POST", {"profile":"test"})[0] == 200
    code, view = _request(f"{base}/api/advisories")
    assert code == 200 and view["rows"][0]["classifications"] == []
    batch = [observation(), observation("owner_access", "private", "owner_attestation")]
    data = {"scan_id": view["scan_id"], "records": batch}
    assert _request(f"{base}/api/advisories/import", "POST", data, with_token=False)[0] in (401, 403)
    code, result = _request(f"{base}/api/advisories/import", "POST", data)
    assert code == 200 and result["inserted"] == 2
    assert result["rows"][0]["recommendation"] == "Review excessive access to sensitive data"
    assert _request(f"{base}/api/advisories/import", "POST", data)[1]["duplicates"] == 2
    assert _request(f"{base}/api/advisories/import", "POST", dict(data, scan_id="old"))[0] == 409


def test_stale_evidence_and_protected_volume(tmp_path):
    row = asset("aws_ebs_volume", "vol-1")
    row["details"]["attachment_state"] = "unattached"
    store = AdvisoryStore(tmp_path/"db")
    held = observation("owner_retention", "legal_hold", "owner_attestation", resource_id="vol-1")
    store.import_records("x", [row], [held])
    assert assess_assets([row], store.latest("x"))[0]["recommendation"] == "Preserve asset under legal hold"
    old = observation(expires_at=(datetime.now(timezone.utc)-timedelta(hours=1)).isoformat())
    store.import_records("x", [asset()], [old])
    bucket = assess_assets([asset()], store.latest("x"))[0]
    assert bucket["classifications"] == [] and bucket["observations"][0]["stale"]


def test_held_bucket_keeps_access_and_runtime_reviews(local_server, fake_engine):
    base, _ = local_server
    fake_engine.inventory = [asset()]
    assert _request(f"{base}/api/scan/aws", "POST", {"profile": "test"})[0] == 200
    _, view = _request(f"{base}/api/advisories")
    records = [observation(), observation("owner_retention", "legal_hold", "owner_attestation"),
               observation("owner_access", "private", "owner_attestation"),
               observation("firewall", "flow_alert", "event")]
    code, result = _request(f"{base}/api/advisories/import", "POST",
                            {"scan_id": view["scan_id"], "records": records})
    assert code == 200
    row = result["rows"][0]
    assert row["recommendation"] == "Preserve asset under legal hold"
    assert row["review_actions"] == [
        row["recommendation"], "Review excessive access to sensitive data",
        "Investigate signal and reread current configuration",
    ]
    assert _request(f"{base}/api/advisories")[1]["rows"][0]["review_actions"] == row["review_actions"]


def test_approval_digest_changes_with_target_patch_and_preconditions():
    f = {"rule_id":"rule", "account_id":"111", "resource_name":"same", "source":"live",
         "source_file":"aws://111/us-east-1/s3/same", "patch_ir":{"ops":[]}}
    for change in [{"account_id":"222"}, {"resource_incarnation":"new"}, {"patch_ir":{"ops":[1]}},
                   {"hcl_before":"new"}, {"review_context":{"workspace":"different"}}]:
        assert proposal_digest(f) != proposal_digest(dict(f, **change))
        updated = dict(f, finding_id="new", auto_apply_status="NEEDS_APPROVAL", **change)
        carry_over_findings([dict(f, auto_apply_status="APPROVED", finding_id="old")], [], [updated],
                            scan_id="scan-2", verified_at="now")
        assert updated["auto_apply_status"] == "NEEDS_APPROVAL"


def test_rule_contract_refuses_inadequate_receipt():
    bucket = asset()
    finding = {"source_file":"aws://111122223333/ap-south-1/s3/example", "source":"live",
               "rule_contract": s3_contract.VERSION, "policy_sha256":s3_contract.POLICY_SHA256,
               "rule_id":s3_contract.RULE, "resource_incarnation":"v1", "canonical_resource_id":bucket["resource_id"]}
    cov = aws.CoverageRecorder("aws")
    cov.account(bucket["account_id"])
    cov.collector(bucket["account_id"], aws.GLOBAL, "s3", aws.COMPLETE)
    assert not absence_is_evidence(cov.to_dict(), finding)[0]
    receipt = {"version":s3_contract.VERSION, "policy_sha256":s3_contract.POLICY_SHA256,
               "read":s3_contract.READ, "flags":dict.fromkeys(s3_contract.FLAGS, True), "incarnation":"v1"}
    cov.scope["s3_public_block"] = {bucket["account_id"]:{bucket["resource_id"]:receipt}}
    assert absence_is_evidence(cov.to_dict(), finding)[0]
    receipt["incarnation"] = "v2"
    assert not absence_is_evidence(cov.to_dict(), finding)[0]


def test_exposure_needs_both_restriction_reads():
    assert aws._effective_s3_exposure({}, None, True)[0] == "unknown"
    assert aws._effective_s3_exposure(None, {}, True)[0] == "unknown"


def test_s3_contract_check_policy_enforced(tmp_path, monkeypatch):
    import shutil
    from local_engine import workflow_engine

    # Real policy directory passes contract verification
    s3_contract.check_policy(workflow_engine.get_policy_dir())

    # Tampered cis_s3_public_access_block.rego must be rejected even without altering frozen projection.py
    bad_policy = tmp_path / "policy"
    shutil.copytree(workflow_engine.get_policy_dir(), bad_policy)
    target = bad_policy / s3_contract.POLICY_PATH
    target.write_text(target.read_text(encoding="utf-8") + "\n# tampered\n", encoding="utf-8")

    with pytest.raises(ValueError, match="S3 rule changed"):
        s3_contract.check_policy(bad_policy)

    monkeypatch.setattr(workflow_engine, "get_policy_dir", lambda: bad_policy)
    monkeypatch.setenv("ARGUS_DATA_DIR", str(tmp_path / "data"))
    with pytest.raises(ValueError, match="S3 rule changed"):
        workflow_engine._run_airlock_projection(
            {
                "finding_id": "F-TF-TEST",
                "rule_id": s3_contract.RULE,
                "resource_id": "arn:aws:s3:::example",
                "resource_type": s3_contract.RESOURCE_TYPE,
                "attributes": dict.fromkeys(s3_contract.FLAGS, False),
            }
        )
