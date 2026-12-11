"""Identity and optimistic review preconditions for the local workspace."""

import hashlib
import json


def digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def finding_identity(finding):
    source_file = finding.get("source_file") or ""
    live = source_file.startswith("aws://") or finding.get("source") == "live"
    if live:
        # Legacy snapshots contain an opaque resource_id. The scanner URI includes
        # the owning account and service. New snapshots also carry a canonical ID.
        target = finding.get("canonical_resource_id") or source_file or finding.get("resource_id")
        return ["aws", finding.get("account_id"), finding.get("region"), source_file, target,
                finding.get("resource_type"), finding.get("rule_id")]
    return ["iac", source_file, finding.get("resource_address") or finding.get("resource_name"),
            finding.get("resource_type"), finding.get("rule_id")]


def proposal_digest(finding):
    fields = ("rule_contract", "policy_sha256", "resource_incarnation", "hcl_before", "patch_ir", "change_plan", "diff",
              "gate_status", "gate_checks", "plan_file", "review_context")
    content = {key: finding.get(key) for key in fields}
    if isinstance(content["patch_ir"], dict):
        # Display IDs are allocated in scan order. The identity above binds the actual target.
        content["patch_ir"] = {k: v for k, v in content["patch_ir"].items() if k != "finding_id"}
    return digest([finding_identity(finding), content])
