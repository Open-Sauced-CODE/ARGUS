"""Exact, scoped retrieval over approved ARGUS policy references and generic runbooks.

Never contains customer Terraform code, demo answers, or held-out evaluation labels.
Enforces workspace scope, role permissions, version, freshness, and withdrawal at
both query time and dereference time.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

CORPUS_VERSION = "argus-approved-corpus/1"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


APPROVED_REFERENCES: List[Dict[str, Any]] = [
    {
        "doc_id": "ref-s3-pab-contract-v1",
        "version": 1,
        "publisher": "ARGUS Policy Engineering",
        "rule_ids": ["cis.s3_public_access_block", "dpdp.rule6_public_exposure"],
        "resource_types": ["AWSS3Bucket"],
        "workspace_scope": "global",
        "allowed_roles": ["analyst", "security_reviewer", "data_owner", "auditor"],
        "effective_from": "2026-01-01T00:00:00Z",
        "expires_at": "2028-01-01T00:00:00Z",
        "withdrawn": False,
        "title": "S3 Block Public Access Contract (s3-public-block/1)",
        "excerpt": (
            "Enabling block_public_acls, block_public_policy, ignore_public_acls, and "
            "restrict_public_buckets on aws_s3_bucket_public_access_block blocks public ACLs and "
            "public bucket policies while preserving authenticated IAM identity-based access within "
            "the same AWS account. Cross-account effective access requires separate IAM/KMS/bucket-policy "
            "evaluation and cannot be established from Public Access Block settings alone."
        ),
    },
    {
        "doc_id": "ref-s3-pab-runbook-v1",
        "version": 1,
        "publisher": "ARGUS Defensive Runbook Library",
        "rule_ids": ["cis.s3_public_access_block", "dpdp.rule6_public_exposure"],
        "resource_types": ["AWSS3Bucket"],
        "workspace_scope": "global",
        "allowed_roles": ["analyst", "security_reviewer", "data_owner", "auditor"],
        "effective_from": "2026-01-01T00:00:00Z",
        "expires_at": "2028-01-01T00:00:00Z",
        "withdrawn": False,
        "title": "Runbook: Private Bucket with Named Service Reader",
        "excerpt": (
            "Before proposing aws_s3_bucket_public_access_block, confirm with the data owner that "
            "no public website or anonymous download relies on the bucket, and confirm whether a "
            "named internal IAM service reader is declared. Verify source changes on the exact PR "
            "commit and keep live deployment verification pending until an authorized provider read."
        ),
    },
    {
        "doc_id": "ref-ownership-authority-v1",
        "version": 1,
        "publisher": "ARGUS Governance",
        "rule_ids": ["cis.s3_public_access_block", "dpdp.rule6_public_exposure"],
        "resource_types": ["AWSS3Bucket"],
        "workspace_scope": "global",
        "allowed_roles": ["analyst", "security_reviewer", "data_owner", "auditor"],
        "effective_from": "2026-01-01T00:00:00Z",
        "expires_at": "2028-01-01T00:00:00Z",
        "withdrawn": False,
        "title": "Code Reviewers vs Data-Policy Authority",
        "excerpt": (
            "CODEOWNERS identifies code reviewers for pull requests; it does not establish "
            "data-policy authority. Accountable owner decisions require an explicit ownership "
            "record or signed owner attestation pinning environment, principal, resource, and expiry."
        ),
    },
]


class RetrievalRegistry:
    """In-memory + mutable-copy registry supporting withdrawal and tenant-scoped tests."""

    def __init__(self, docs: Optional[List[Dict[str, Any]]] = None):
        self._docs: List[Dict[str, Any]] = [
            dict(d, sha256=_sha(json.dumps(d, sort_keys=True)))
            for d in (docs if docs is not None else APPROVED_REFERENCES)
        ]

    def withdraw(self, doc_id: str) -> bool:
        for d in self._docs:
            if d["doc_id"] == doc_id:
                d["withdrawn"] = True
                return True
        return False

    def add_doc(self, doc: Dict[str, Any]) -> None:
        copy_doc = dict(doc, sha256=_sha(json.dumps(doc, sort_keys=True)))
        self._docs.append(copy_doc)

    def _eligible(
        self,
        doc: Dict[str, Any],
        *,
        workspace_id: str,
        role: str,
        as_of: str,
    ) -> tuple[bool, Optional[str]]:
        if doc.get("withdrawn"):
            return False, "withdrawn"
        scope = doc.get("workspace_scope")
        if scope not in ("global", workspace_id):
            return False, "workspace_forbidden"
        if role not in (doc.get("allowed_roles") or []):
            return False, "role_forbidden"
        if doc.get("effective_from") and as_of < doc["effective_from"]:
            return False, "not_yet_effective"
        if doc.get("expires_at") and as_of >= doc["expires_at"]:
            return False, "expired"
        return True, None

    def query(
        self,
        *,
        workspace_id: str,
        role: str,
        rule_id: str,
        resource_type: str,
        as_of: Optional[str] = None,
    ) -> Dict[str, Any]:
        now = as_of or _now_iso()
        admitted: List[Dict[str, Any]] = []
        rejected: List[Dict[str, Any]] = []
        for doc in self._docs:
            if rule_id not in (doc.get("rule_ids") or []):
                continue
            if resource_type and doc.get("resource_types") and resource_type not in doc["resource_types"]:
                continue
            ok, reason = self._eligible(doc, workspace_id=workspace_id, role=role, as_of=now)
            if ok:
                admitted.append(
                    {
                        "doc_id": doc["doc_id"],
                        "version": doc["version"],
                        "sha256": doc["sha256"],
                        "publisher": doc["publisher"],
                        "title": doc["title"],
                        "excerpt": doc["excerpt"],
                    }
                )
            else:
                rejected.append({"doc_id": doc["doc_id"], "reason": reason})

        return {
            "corpus_version": CORPUS_VERSION,
            "workspace_id": workspace_id,
            "role": role,
            "rule_id": rule_id,
            "as_of": now,
            "admitted": admitted,
            "rejected": rejected,
        }

    def dereference(
        self,
        doc_id: str,
        *,
        workspace_id: str,
        role: str,
        as_of: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        now = as_of or _now_iso()
        for doc in self._docs:
            if doc["doc_id"] == doc_id:
                ok, _ = self._eligible(doc, workspace_id=workspace_id, role=role, as_of=now)
                if not ok:
                    return None
                return dict(doc)
        return None
