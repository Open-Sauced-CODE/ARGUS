"""ARGUS Unified Backend API Server & Engine
Provides live REST API endpoints for the ARGUS Web Dashboard, connecting:
- Real Ollama Local Model synthesis (argus-m1-sft / argus-m1-rft-v2)
- Real Privacy Airlock & HMAC-SHA256 Cryptographic Receipts
- Real OPA Rego Verification Gate
- Real DPDP Act 2023 & CIS Compliance Auditing
- Real Attack Graph & Interdiction Calculations
- Indian Startup Case Study: SwasthyaPay Technologies (AWS ap-south-1 Mumbai)
"""

from __future__ import annotations

import calendar
import copy
import hmac
import html
import inspect
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
import threading
import time
from collections import OrderedDict
from http import HTTPStatus
from http.server import HTTPServer, SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

# Ensure root ARGUS repo (or PyInstaller _MEIPASS) is on sys.path
_MEIPASS = getattr(sys, "_MEIPASS", None)
REPO_ROOT = Path(_MEIPASS).resolve() if _MEIPASS else Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from local_engine.review import digest, finding_identity, proposal_digest
from local_engine.advisory import AdvisoryStore, assess_assets, now_utc


def get_runtime_mode() -> str:
    mode = os.getenv("ARGUS_RUNTIME_MODE", "cloud_showcase").strip().lower()
    return "local_agent" if mode == "local_agent" else "cloud_showcase"


# -----------------------------------------------------------------------------
# LOCAL AGENT ACCESS CONTROL
# -----------------------------------------------------------------------------
# In local_agent mode the server holds the user's scan results and can drive AWS
# scans, git clones and native dialogs. Browsers let any website send requests to
# 127.0.0.1, so every /api/* call (except the two probes below) must carry a
# per-launch session token, and the Host header must be a loopback name (blocks
# DNS rebinding). The token is only handed out inside the index.html this server
# serves to loopback hosts; other origins cannot read that page.

_SESSION_TOKEN = os.environ.get("ARGUS_SESSION_TOKEN", "").strip() or secrets.token_urlsafe(32)

# Reachable without a token. /api/local/status returns a reduced payload when unauthenticated.
TOKEN_EXEMPT_API_PATHS = frozenset({"/api/health", "/api/local/status"})

# POST bodies above this size are not read for requests without a valid session token.
_MAX_UNAUTHENTICATED_BODY = 1 << 20
# Request bodies are read into memory, so cap them. The hosted preview only takes small JSON; the local
# agent accepts inline `terraform show -json` plans, which can be large.
_MAX_SHOWCASE_BODY = 64 << 10
_MAX_LOCAL_BODY = 64 << 20

_LOOPBACK_HOSTNAMES = frozenset({"127.0.0.1", "localhost", "::1"})

# Public ARGUS portal origins allowed to probe a running local agent (status only).
_DEFAULT_PORTAL_ORIGINS = (
    "http://13.201.224.53",
    "http://ec2-13-201-224-53.ap-south-1.compute.amazonaws.com",
)


def get_session_token() -> str:
    """Per-process local-agent session token (or ARGUS_SESSION_TOKEN when set)."""
    return _SESSION_TOKEN


def _portal_origins() -> tuple:
    extra = os.environ.get("ARGUS_PORTAL_ORIGINS", "")
    configured = tuple(o.strip().rstrip("/") for o in extra.split(",") if o.strip())
    return configured + _DEFAULT_PORTAL_ORIGINS


def _allowed_local_hostnames() -> frozenset:
    extra = os.environ.get("ARGUS_ALLOWED_HOSTS", "")
    return _LOOPBACK_HOSTNAMES | {h.strip().lower() for h in extra.split(",") if h.strip()}


def _is_loopback_origin(origin: str) -> bool:
    try:
        parsed = urlparse(origin)
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and (parsed.hostname or "").lower() in _LOOPBACK_HOSTNAMES


# Import real ARGUS engines with safe fallbacks (zero mandatory pip deps in cloud_showcase mode)
try:
    from cryptography.fernet import Fernet
    from privacy.airlock.airlock import run_airlock
    from privacy.vault.vault import TokenVault
    AIRLOCK_AVAILABLE = True
except Exception:
    AIRLOCK_AVAILABLE = False
    run_airlock = None
    TokenVault = None

try:
    from remediate.templates import match as template_match
    TEMPLATE_AVAILABLE = True
except Exception:
    TEMPLATE_AVAILABLE = False
    template_match = None

try:
    from remediate.local_model import generate
    MODEL_AVAILABLE = True
except Exception:
    MODEL_AVAILABLE = False
    generate = None

try:
    from ml.mutation_engine.qa.gate_stub import gate_many
    GATE_AVAILABLE = True
except Exception:
    GATE_AVAILABLE = False
    gate_many = None

try:
    from local_engine.paths import find_opa_binary, get_exports_dir, get_m2_status
    from local_engine.state_store import LocalStateStore
    from local_engine.ollama_manager import (
        check_ollama_status,
        discover_local_ggufs,
        ensure_ollama_running,
        get_pull_status,
        register_local_gguf,
        start_pull_ollama_model,
    )
    from local_engine.repo_manager import (
        clone_terraform_repo,
        list_aws_cli_profiles,
        pick_local_path,
    )
    from local_engine.hcl_writer import build_audit_bundle_zip, export_finding_patch
    from local_engine.scanners.terraform_scanner import scan_terraform_directory
    from local_engine.scanners.aws_scanner import IamGuardBlockedError, scan_aws_account
    from local_engine.pipeline_orchestrator import run_local_scan_pipeline
    LOCAL_ENGINE_AVAILABLE = True
except Exception:
    LOCAL_ENGINE_AVAILABLE = False
    find_opa_binary = None
    get_exports_dir = None
    get_m2_status = None
    LocalStateStore = None
    check_ollama_status = None
    discover_local_ggufs = None
    ensure_ollama_running = None
    get_pull_status = None
    register_local_gguf = None
    start_pull_ollama_model = None
    clone_terraform_repo = None
    list_aws_cli_profiles = None
    pick_local_path = None
    build_audit_bundle_zip = None
    export_finding_patch = None
    scan_terraform_directory = None
    IamGuardBlockedError = PermissionError
    scan_aws_account = None
    run_local_scan_pipeline = None

# Phase 7: single-finding re-remediation and the trust layer (M2 status, drift breaker).
try:
    from local_engine.pipeline_orchestrator import remediate_single_finding
except Exception:
    remediate_single_finding = None
try:
    from remediate.pipeline.breaker import default_breaker
    from remediate.pipeline.trust import UNCERTIFIED_BANNER, get_engine as get_trust_engine
except Exception:
    default_breaker = None
    get_trust_engine = None
    UNCERTIFIED_BANNER = "Autonomous Apply: Disabled (Awaiting Certification)"

# Newer local-engine helpers. Each is optional so the API keeps working (with a clear
# "unavailable" error) in builds that predate them.
try:
    from local_engine.scanners.tfplan_scanner import scan_terraform_plan
except Exception:
    scan_terraform_plan = None

try:
    from local_engine.remediation import aws_cli_fix, export_patch_file, open_pull_request
except Exception:
    aws_cli_fix = None
    export_patch_file = None
    open_pull_request = None

try:
    from local_engine.paths import get_data_dir, get_deploy_dir, get_or_create_external_id, get_state_db_path
except Exception:
    get_data_dir = None
    get_deploy_dir = None
    get_or_create_external_id = None
    get_state_db_path = None

try:
    from local_engine.workflow_store import (
        WorkflowConflictError,
        WorkflowNotFoundError,
        WorkflowStore,
        WorkspaceAccessError,
    )
    from local_engine.workflow_engine import WorkflowCoordinator
    from local_engine.github_pr import inspect_repo_revision as _inspect_repo_revision
    WORKFLOW_AVAILABLE = True
except Exception:
    WorkflowConflictError = ValueError
    WorkflowNotFoundError = KeyError
    WorkspaceAccessError = PermissionError
    WorkflowStore = None
    WorkflowCoordinator = None
    _inspect_repo_revision = None
    WORKFLOW_AVAILABLE = False

BUILTIN_SCENARIOS = {
    "encryption": {
        "title": "S3 Bucket Default Server-Side Encryption Missing [CIS 2.1.1]",
        "rule_id": "cis.s3_default_encryption",
        "blast_radius": 0.720,
        "exploit_path": "Unencrypted Storage -> Data Leak in Transit/Rest",
        "raw": {
            "finding_id": "F-LIVE-43",
            "resource_id": "production-finance-ledger-2026",
            "resource_type": "AWSS3Bucket",
            "attributes": {
                "name": "production-finance-ledger-2026",
                "arn": "arn:aws:s3:::production-finance-ledger-2026",
                "account_id": "987654321098",
                "region": "ap-south-1",
                "default_encryption": False,
                "encryption_algorithm": "none",
                "tags": {"environment": "production", "owner": "finance-admin@enterprise.in", "secret_note": "AKIAIOSFODNN7EXAMPLE"}
            }
        },
        "hcl_before": 'resource "aws_s3_bucket" "finance_ledger" {\n  bucket = "production-finance-ledger-2026"\n  # Server-side encryption missing\n}',
        "hcl_after": 'resource "aws_s3_bucket_server_side_encryption_configuration" "finance_ledger" {\n  bucket = aws_s3_bucket.finance_ledger.id\n+ rule {\n+   apply_server_side_encryption_by_default {\n+     sse_algorithm = "aws:kms"\n+   }\n+   bucket_key_enabled = true\n+ }\n}'
    },
    "public": {
        "title": "S3 Public Access Block Disabled [India DPDP Act 2023 Rule 6]",
        "rule_id": "dpdp.rule6_public_exposure",
        "blast_radius": 0.880,
        "exploit_path": "Public S3 Bucket -> Unauthorized Citizen PII Exfiltration",
        "raw": {
            "finding_id": "F-LIVE-12",
            "resource_id": "indian-citizen-medical-records-store",
            "resource_type": "AWSS3BucketPublicAccessBlock",
            "attributes": {
                "name": "indian-citizen-medical-records-store",
                "arn": "arn:aws:s3:::indian-citizen-medical-records-store",
                "account_id": "123456789012",
                "region": "ap-south-1",
                "block_public_acls": False,
                "block_public_policy": False,
                "ignore_public_acls": False,
                "restrict_public_buckets": False,
                "user_data": "aadhaar 4532 8912 0019",
                "tags": {"compliance": "dpdp-sensitive", "backup_key": "AKIAIOSFODNN7EXAMPLE"}
            }
        },
        "hcl_before": 'resource "aws_s3_bucket_public_access_block" "records" {\n  bucket = aws_s3_bucket.medical_records.id\n  block_public_acls       = false\n  block_public_policy     = false\n  ignore_public_acls      = false\n  restrict_public_buckets = false\n}',
        "hcl_after": 'resource "aws_s3_bucket_public_access_block" "records" {\n  bucket = aws_s3_bucket.medical_records.id\n- block_public_acls       = false\n- block_public_policy     = false\n- ignore_public_acls      = false\n- restrict_public_buckets = false\n+ block_public_acls       = true\n+ block_public_policy     = true\n+ ignore_public_acls      = true\n+ restrict_public_buckets = true\n}'
    },
    "admin": {
        "title": "IAM Full Administrator Wildcard Policy [CIS 1.16]",
        "rule_id": "cis.iam_no_full_admin",
        "blast_radius": 0.950,
        "exploit_path": "Wildcard Privilege Escalation -> Full Cloud Account Takeover",
        "raw": {
            "finding_id": "F-LIVE-89",
            "resource_id": "developer-temp-admin-policy",
            "resource_type": "AWSIAMPolicy",
            "attributes": {
                "name": "developer-temp-admin-policy",
                "arn": "arn:aws:iam::123456789012:policy/DevAdminAccess",
                "account_id": "123456789012",
                "Action": "*",
                "Resource": "*",
                "Effect": "Allow"
            }
        },
        "hcl_before": 'resource "aws_iam_policy" "dev_admin" {\n  name   = "DevAdminAccess"\n  policy = jsonencode({\n    Action   = "*"\n    Resource = "*"\n    Effect   = "Allow"\n  })\n}',
        "hcl_after": '# ARGUS Escalate Router Triggered: cis.iam_no_full_admin\n# Wildcard policy requires human security architect privilege minimization.\n# Routed to Tier 3 Architect Review Queue (Zero unauthorized auto-downgrades).'
    },
    "logging": {
        "title": "S3 Access Logging Inactive [India DPDP Act Audit Requirement]",
        "rule_id": "dpdp.rule6_logging",
        "blast_radius": 0.580,
        "exploit_path": "Unlogged Access -> Inability to Perform Forensic Breach Audit",
        "raw": {
            "finding_id": "F-LIVE-77",
            "resource_id": "customer-pii-audit-storage",
            "resource_type": "AWSS3Bucket",
            "attributes": {
                "name": "customer-pii-audit-storage",
                "arn": "arn:aws:s3:::customer-pii-audit-storage",
                "account_id": "123456789012",
                "region": "ap-south-1",
                "logging_enabled": False
            }
        },
        "hcl_before": 'resource "aws_s3_bucket" "audit_storage" {\n  bucket = "customer-pii-audit-storage"\n  # Server access logging disabled\n}',
        "hcl_after": 'resource "aws_s3_bucket_logging" "audit_storage" {\n  bucket = aws_s3_bucket.audit_storage.id\n+ target_bucket = aws_s3_bucket.central_logs.id\n+ target_prefix = "s3-access-logs/"\n}'
    }
}

try:
    from demo import SCENARIOS as DEMO_SCENARIOS
except Exception:
    DEMO_SCENARIOS = BUILTIN_SCENARIOS

if not DEMO_SCENARIOS:
    DEMO_SCENARIOS = BUILTIN_SCENARIOS

# -----------------------------------------------------------------------------
# REAL STARTUP CASE STUDY DATA: SwasthyaPay Technologies (ap-south-1 Mumbai)
# -----------------------------------------------------------------------------

INITIAL_GRAPH = {
    "nodes": [
        {
            "id": "arn:aws:iam::123456789012:user/developer-raynor",
            "label": "developer-raynor",
            "kind": "user",
            "risk": 87,
            "isEntry": True,
            "isCrownJewel": False,
            "x": 80,
            "y": 140,
            "details": {
                "account": "123456789012",
                "role": "Backend Lead",
                "compromised": True,
                "notes": "Leaked access key AKIAIOSFODNN7EXAMPLE detected in public commit"
            }
        },
        {
            "id": "arn:aws:iam::123456789012:key/dev-access-key",
            "label": "dev-access-key",
            "kind": "key",
            "risk": 78,
            "isEntry": False,
            "isCrownJewel": False,
            "x": 220,
            "y": 140,
            "details": {
                "key_id": "AKIAIOSFODNN7EXAMPLE",
                "created": "2026-08-14",
                "status": "Active"
            }
        },
        {
            "id": "arn:aws:ec2:ap-south-1:123456789012:security-group/sg-bastion",
            "label": "bastion-sg",
            "kind": "sg",
            "risk": 84,
            "isEntry": False,
            "isCrownJewel": False,
            "x": 260,
            "y": 320,
            "details": {
                "group_id": "sg-0a1b2c3d4e",
                "ingress": "0.0.0.0/0:22 (SSH)",
                "violates": "CIS 4.1 SSH Ingress"
            }
        },
        {
            "id": "arn:aws:iam::123456789012:role/ec2-runner-role",
            "label": "ec2-runner-role",
            "kind": "role",
            "risk": 81,
            "isEntry": False,
            "isCrownJewel": False,
            "x": 420,
            "y": 320,
            "details": {
                "arn": "arn:aws:iam::123456789012:role/ec2-runner-role",
                "instance_profile": "ec2-runner-profile"
            }
        },
        {
            "id": "arn:aws:iam::123456789012:role/app-deployer-role",
            "label": "app-deployer-role",
            "kind": "role",
            "risk": 89,
            "isEntry": False,
            "isCrownJewel": False,
            "x": 480,
            "y": 140,
            "details": {
                "arn": "arn:aws:iam::123456789012:role/app-deployer-role",
                "trust": "sts:AssumeRole"
            }
        },
        {
            "id": "arn:aws:iam::123456789012:policy/admin-policy-stmt",
            "label": "admin-policy-stmt",
            "kind": "stmt",
            "risk": 95,
            "isEntry": False,
            "isCrownJewel": False,
            "x": 680,
            "y": 140,
            "details": {
                "action": "iam:CreatePolicyVersion",
                "resource": "*",
                "privesc": "Direct privilege escalation to AWS Administrator"
            }
        },
        {
            "id": "arn:aws:iam::123456789012:role/prod-read-role",
            "label": "prod-read-role",
            "kind": "role",
            "risk": 74,
            "isEntry": False,
            "isCrownJewel": False,
            "x": 720,
            "y": 320,
            "details": {
                "scope": "s3:GetObject, s3:ListBucket"
            }
        },
        {
            "id": "arn:aws:s3:::customer-data",
            "label": "customer-data",
            "kind": "bucket",
            "risk": 99,
            "isEntry": False,
            "isCrownJewel": True,
            "x": 900,
            "y": 230,
            "details": {
                "bucket": "swasthya-customer-kyc-docs",
                "contents": "Indian Citizen Aadhaar & PAN Card KYC PII",
                "dpdp_status": "CRITICAL NON-COMPLIANCE",
                "violations": ["Rule 6 Public Exposure", "Rule 6 Missing KMS Encryption"]
            }
        }
    ],
    "edges": [
        {
            "source": "arn:aws:iam::123456789012:user/developer-raynor",
            "target": "arn:aws:iam::123456789012:key/dev-access-key",
            "etype": "USES_KEY",
            "p": 0.95,
            "isAttackPath": True
        },
        {
            "source": "arn:aws:iam::123456789012:key/dev-access-key",
            "target": "arn:aws:iam::123456789012:role/app-deployer-role",
            "etype": "CAN_ASSUME",
            "p": 0.88,
            "isAttackPath": True
        },
        {
            "source": "arn:aws:iam::123456789012:key/dev-access-key",
            "target": "arn:aws:ec2:ap-south-1:123456789012:security-group/sg-bastion",
            "etype": "RULE_TO_SG",
            "p": 0.60,
            "isAttackPath": False
        },
        {
            "source": "arn:aws:ec2:ap-south-1:123456789012:security-group/sg-bastion",
            "target": "arn:aws:iam::123456789012:role/ec2-runner-role",
            "etype": "CAN_ASSUME",
            "p": 0.75,
            "isAttackPath": False
        },
        {
            "source": "arn:aws:iam::123456789012:role/app-deployer-role",
            "target": "arn:aws:iam::123456789012:policy/admin-policy-stmt",
            "etype": "CAN_ESCALATE",
            "p": 0.92,
            "isAttackPath": True
        },
        {
            "source": "arn:aws:iam::123456789012:role/ec2-runner-role",
            "target": "arn:aws:iam::123456789012:policy/admin-policy-stmt",
            "etype": "CAN_ESCALATE",
            "p": 0.70,
            "isAttackPath": False
        },
        {
            "source": "arn:aws:iam::123456789012:policy/admin-policy-stmt",
            "target": "arn:aws:iam::123456789012:role/prod-read-role",
            "etype": "CAN_ASSUME",
            "p": 0.85,
            "isAttackPath": False
        },
        {
            "source": "arn:aws:iam::123456789012:policy/admin-policy-stmt",
            "target": "arn:aws:s3:::customer-data",
            "etype": "DIRECT_ADMIN",
            "p": 0.96,
            "isAttackPath": True
        },
        {
            "source": "arn:aws:iam::123456789012:role/prod-read-role",
            "target": "arn:aws:s3:::customer-data",
            "etype": "CAN_ACCESS",
            "p": 0.82,
            "isAttackPath": False
        }
    ]
}

INITIAL_FINDINGS = [
    {
        "finding_id": "F-b42cc0f7",
        "rule_id": "dpdp.rule6_public_exposure",
        "rule_title": "Rule 6 Public access",
        "title": "Restrict public access to swasthya-citizen-health-records",
        "resource_id": "BUCKET_1",
        "resource_type": "AWSS3Bucket",
        "severity": "CRITICAL",
        "status": "NEEDS_REVIEW",
        "auto_apply_status": "NEEDS_APPROVAL",
        "m2_confidence": None,
        "confidence": "n/a",
        "threshold": 0.95,
        "conformal_threshold": 0.95,
        "certified": False,
        "reason": "Human approval required. Citizen health records require human verification.",
        "escalated": False,
        "tier_used": "T1",
        "generator_model": "argus-m1-sft",
        "latency_ms": 142.3,
        "cost": 1,
        "edges_covered": ["arn:aws:iam::123456789012:policy/admin-policy-stmt->arn:aws:s3:::customer-data"],
        "patch_ir": {
            "finding_id": "F-b42cc0f7",
            "resource_ref": "BUCKET_1",
            "ops": [
                {"op": "set_attr", "attr": "block_public_acls", "value": True},
                {"op": "set_attr", "attr": "block_public_policy", "value": True},
                {"op": "set_attr", "attr": "ignore_public_acls", "value": True},
                {"op": "set_attr", "attr": "restrict_public_buckets", "value": True}
            ],
            "rationale_ref": "dpdp.rule6_public_exposure"
        },
        "diff": {
            "before": "resource \"aws_s3_bucket_public_access_block\" \"records\" {\n  bucket = aws_s3_bucket.medical_records.id\n  block_public_acls       = false\n  block_public_policy     = false\n  ignore_public_acls      = false\n  restrict_public_buckets = false\n}",
            "after": "resource \"aws_s3_bucket_public_access_block\" \"records\" {\n  bucket = aws_s3_bucket.medical_records.id\n+ block_public_acls       = true\n+ block_public_policy     = true\n+ ignore_public_acls      = true\n+ restrict_public_buckets = true\n}"
        },
        "privacy_receipt_id": "rcpt-F-b42cc0f7"
    },
    {
        "finding_id": "F-712ca891",
        "rule_id": "dpdp.rule6_public_exposure",
        "rule_title": "Rule 6 Public access",
        "title": "Turn on object versioning for swasthya-customer-kyc-docs",
        "resource_id": "BUCKET_1",
        "resource_type": "AWSS3Bucket",
        "severity": "HIGH",
        "status": "NEEDS_REVIEW",
        "auto_apply_status": "NEEDS_APPROVAL",
        "m2_confidence": None,
        "confidence": "n/a",
        "threshold": 0.95,
        "conformal_threshold": 0.95,
        "certified": False,
        "reason": "Human approval required (autonomy is off until M2 is calibrated).",
        "escalated": False,
        "tier_used": "T0",
        "generator_model": "deterministic_template",
        "latency_ms": 0.6,
        "cost": 1,
        "patch_ir": {
            "finding_id": "F-712ca891",
            "resource_ref": "BUCKET_1",
            "ops": [
                {"op": "enable_feature", "attr": "versioning_status", "value": "Enabled"}
            ],
            "rationale_ref": "dpdp.rule6_versioning"
        },
        "diff": {
            "before": "resource \"aws_s3_bucket_versioning\" \"kyc\" {\n  status = \"Suspended\"\n}",
            "after": "resource \"aws_s3_bucket_versioning\" \"kyc\" {\n+ status = \"Enabled\"\n}"
        },
        "privacy_receipt_id": "rcpt-F-712ca891"
    },
    {
        "finding_id": "F-893de412",
        "rule_id": "cis.iam_key_rotation",
        "rule_title": "CIS 1.14 Key rotation",
        "title": "Rotate compromised access keys for developer-raynor",
        "resource_id": "KEY_1",
        "resource_type": "AWSIAMAccessKey",
        "severity": "CRITICAL",
        "status": "NEEDS_REVIEW",
        "auto_apply_status": "NEEDS_APPROVAL",
        "m2_confidence": None,
        "confidence": "n/a",
        "threshold": 0.95,
        "conformal_threshold": 0.95,
        "certified": False,
        "reason": "Key rotation invalidates active developer session. Requires team sync.",
        "escalated": False,
        "tier_used": "T1",
        "generator_model": "argus-m1-sft",
        "latency_ms": 118.4,
        "cost": 1,
        "edges_covered": ["arn:aws:iam::123456789012:user/developer-raynor->arn:aws:iam::123456789012:key/dev-access-key"],
        "patch_ir": {
            "finding_id": "F-893de412",
            "resource_ref": "KEY_1",
            "ops": [
                {"op": "set_attr", "attr": "status", "value": "Inactive"}
            ],
            "rationale_ref": "cis.iam_key_rotation"
        },
        "diff": {
            "before": "resource \"aws_iam_access_key\" \"dev_key\" {\n  status = \"Active\"\n}",
            "after": "resource \"aws_iam_access_key\" \"dev_key\" {\n+ status = \"Inactive\"\n}"
        },
        "privacy_receipt_id": "rcpt-F-893de412"
    },
    {
        "finding_id": "F-e490fa21",
        "rule_id": "dpdp.rule6_encryption",
        "rule_title": "Rule 6 Encryption",
        "title": "Enable KMS CMK encryption on swasthya-customer-kyc-docs",
        "resource_id": "BUCKET_1",
        "resource_type": "AWSS3Bucket",
        "severity": "CRITICAL",
        "status": "ESCALATED",
        "auto_apply_status": "ESCALATED",
        "m2_confidence": None,
        "confidence": "n/a",
        "threshold": 0.95,
        "conformal_threshold": 0.95,
        "certified": False,
        "reason": "Mandatory DPDP Rule 6 Section 8 data safeguard. KMS key alias assignment requires security lead approval.",
        "escalated": True,
        "tier_used": "T3",
        "generator_model": "human",
        "latency_ms": 0.0,
        "cost": 2,
        "patch_ir": {
            "finding_id": "F-e490fa21",
            "resource_ref": "BUCKET_1",
            "ops": [
                {"op": "set_attr", "attr": "sse_algorithm", "value": "aws:kms"},
                {"op": "set_attr", "attr": "bucket_key_enabled", "value": True}
            ],
            "rationale_ref": "dpdp.rule6_encryption"
        },
        "diff": {
            "before": "resource \"aws_s3_bucket\" \"kyc_data\" {\n  bucket = \"swasthya-customer-kyc-docs\"\n  # Missing server-side encryption\n}",
            "after": "resource \"aws_s3_bucket_server_side_encryption_configuration\" \"kyc_enc\" {\n  bucket = aws_s3_bucket.kyc_data.id\n+ rule {\n+   apply_server_side_encryption_by_default {\n+     sse_algorithm     = \"aws:kms\"\n+     kms_master_key_id = aws_kms_key.swasthya_dpdp_key.arn\n+   }\n+   bucket_key_enabled = true\n+ }\n}"
        },
        "privacy_receipt_id": "rcpt-F-e490fa21"
    },
    {
        "finding_id": "F-2309aa11",
        "rule_id": "dpdp.rule7_logging",
        "rule_title": "Rule 7 Logging",
        "title": "Enable CloudTrail S3 Data Events for Citizen PII Audit",
        "resource_id": "TRAIL_1",
        "resource_type": "AWSCloudTrail",
        "severity": "HIGH",
        "status": "NEEDS_REVIEW",
        "auto_apply_status": "NEEDS_APPROVAL",
        "m2_confidence": None,
        "confidence": "n/a",
        "threshold": 0.95,
        "conformal_threshold": 0.95,
        "certified": False,
        "reason": "Human approval required. S3 Data Events impact AWS operational cost.",
        "escalated": False,
        "tier_used": "T1",
        "generator_model": "argus-m1-sft",
        "latency_ms": 133.0,
        "cost": 1,
        "patch_ir": {
            "finding_id": "F-2309aa11",
            "resource_ref": "TRAIL_1",
            "ops": [
                {"op": "set_attr", "attr": "include_management_events", "value": True}
            ],
            "rationale_ref": "dpdp.rule7_logging"
        },
        "diff": {
            "before": "resource \"aws_cloudtrail\" \"main\" {\n  # S3 data event logging disabled\n}",
            "after": "resource \"aws_cloudtrail\" \"main\" {\n+ event_selector {\n+   read_write_type           = \"All\"\n+   include_management_events = true\n+ }\n}"
        },
        "privacy_receipt_id": "rcpt-F-2309aa11"
    },
    {
        "finding_id": "F-4411bb22",
        "rule_id": "dpdp.rule8_retention",
        "rule_title": "Rule 8 Retention",
        "title": "Enforce 180-Day Lifecycle Retention for DPDP Compliance",
        "resource_id": "BUCKET_LOGS",
        "resource_type": "AWSS3Bucket",
        "severity": "MEDIUM",
        "status": "NEEDS_REVIEW",
        "auto_apply_status": "NEEDS_APPROVAL",
        "m2_confidence": None,
        "confidence": "n/a",
        "threshold": 0.95,
        "conformal_threshold": 0.95,
        "certified": False,
        "reason": "Human approval required. Requires confirmation of statutory retention period.",
        "escalated": False,
        "tier_used": "T0",
        "generator_model": "deterministic_template",
        "latency_ms": 0.5,
        "cost": 1,
        "patch_ir": {
            "finding_id": "F-4411bb22",
            "resource_ref": "BUCKET_LOGS",
            "ops": [
                {"op": "add_rule", "attr": "expiration_days", "value": 180}
            ],
            "rationale_ref": "dpdp.rule8_retention"
        },
        "diff": {
            "before": "# No lifecycle configuration present",
            "after": "resource \"aws_s3_bucket_lifecycle_configuration\" \"logs_retention\" {\n+ rule {\n+   id     = \"dpdp-statutory-retention\"\n+   status = \"Enabled\"\n+   expiration { days = 180 }\n+ }\n}"
        },
        "privacy_receipt_id": "rcpt-F-4411bb22"
    },
    {
        "finding_id": "F-5522cc33",
        "rule_id": "dpdp.rule6_encryption",
        "rule_title": "Rule 6 Encryption",
        "title": "Enforce KMS customer-managed key for RDS PostgreSQL",
        "resource_id": "RDS_1",
        "resource_type": "AWSRDSInstance",
        "severity": "HIGH",
        "status": "NEEDS_REVIEW",
        "auto_apply_status": "NEEDS_APPROVAL",
        "m2_confidence": None,
        "confidence": "n/a",
        "threshold": 0.95,
        "conformal_threshold": 0.95,
        "certified": False,
        "reason": "Storage encryption change requires maintenance window recreation.",
        "escalated": False,
        "tier_used": "T1",
        "generator_model": "argus-m1-sft",
        "latency_ms": 147.2,
        "cost": 2,
        "patch_ir": {
            "finding_id": "F-5522cc33",
            "resource_ref": "RDS_1",
            "ops": [
                {"op": "set_attr", "attr": "storage_encrypted", "value": True}
            ],
            "rationale_ref": "dpdp.rule6_encryption"
        },
        "diff": {
            "before": "storage_encrypted = false",
            "after": "+ storage_encrypted = true\n+ kms_key_id        = aws_kms_key.swasthya_dpdp_key.arn"
        },
        "privacy_receipt_id": "rcpt-F-5522cc33"
    },
    {
        "finding_id": "F-6633dd44",
        "rule_id": "cis.sg_ingress_ssh",
        "rule_title": "CIS 4.1 Ingress SSH",
        "title": "Restrict CIDR block 0.0.0.0/0 on bastion ingress",
        "resource_id": "SG_1",
        "resource_type": "AWSEC2SecurityGroup",
        "severity": "CRITICAL",
        "status": "NEEDS_REVIEW",
        "auto_apply_status": "NEEDS_APPROVAL",
        "m2_confidence": None,
        "confidence": "n/a",
        "threshold": 0.95,
        "conformal_threshold": 0.95,
        "certified": False,
        "reason": "Human approval required. Policy change affects production access.",
        "escalated": False,
        "tier_used": "T1",
        "generator_model": "argus-m1-sft",
        "latency_ms": 121.5,
        "cost": 1,
        "edges_covered": ["arn:aws:iam::123456789012:key/dev-access-key->arn:aws:ec2:ap-south-1:123456789012:security-group/sg-bastion"],
        "patch_ir": {
            "finding_id": "F-6633dd44",
            "resource_ref": "SG_1",
            "ops": [
                {"op": "restrict_cidr", "attr": "cidr_blocks", "value": ["10.0.0.0/16"]}
            ],
            "rationale_ref": "cis.sg_ingress_ssh"
        },
        "diff": {
            "before": "cidr_blocks = [\"0.0.0.0/0\"]",
            "after": "+ cidr_blocks = [\"10.0.0.0/16\"]"
        },
        "privacy_receipt_id": "rcpt-F-6633dd44"
    },
    {
        "finding_id": "F-7744ee55",
        "rule_id": "dpdp.rule15_residency",
        "rule_title": "Rule 15 Data Localization",
        "title": "Review Cross-Region Replication from Mumbai (ap-south-1) to us-east-1",
        "resource_id": "BUCKET_REP",
        "resource_type": "AWSS3Bucket",
        "severity": "HIGH",
        "status": "ESCALATED",
        "auto_apply_status": "ESCALATED",
        "m2_confidence": None,
        "confidence": "n/a",
        "threshold": 0.95,
        "conformal_threshold": 0.95,
        "certified": False,
        "reason": "DPDP Act Rule 15 Section 16 prohibits unnotified cross-border transfer of Indian citizen sensitive health data.",
        "escalated": True,
        "tier_used": "T3",
        "generator_model": "human",
        "latency_ms": 0.0,
        "cost": 2,
        "patch_ir": {
            "finding_id": "F-7744ee55",
            "resource_ref": "BUCKET_REP",
            "ops": [
                {"op": "remove_replication", "attr": "destination_region", "value": "us-east-1"}
            ],
            "rationale_ref": "dpdp.rule15_residency"
        },
        "diff": {
            "before": "destination {\n  bucket = \"arn:aws:s3:::swasthya-us-mirror\"\n  region = \"us-east-1\"\n}",
            "after": "# Cross-border replication suspended per DPDP Act Rule 15.\n# Sensitive citizen health data strictly confined to AWS ap-south-1 (Mumbai)."
        },
        "privacy_receipt_id": "rcpt-F-7744ee55"
    },
    # 3 seed findings a human reviewer approved and applied. M2 (the confidence model) is not
    # calibrated yet, so nothing in ARGUS is auto-applied and these carry no M2 score.
    {
        "finding_id": "F-auto-01",
        "rule_id": "dpdp.rule6_public_exposure",
        "rule_title": "Rule 6 Public access",
        "title": "Block public ACLs on backup archive",
        "resource_id": "BUCKET_BACKUP",
        "resource_type": "AWSS3Bucket",
        "severity": "HIGH",
        "status": "APPLIED",
        "auto_apply_status": "APPLIED",
        "m2_confidence": None,
        "confidence": "n/a",
        "threshold": 0.95,
        "conformal_threshold": 0.95,
        "certified": False,
        "reason": "Approved and applied by a human reviewer (Tier 0 template). M2 confidence pending calibration.", "approved_by": "human_reviewer",
        "escalated": False,
        "tier_used": "T0",
        "generator_model": "deterministic_template",
        "latency_ms": 0.4,
        "cost": 1,
        "patch_ir": {
            "finding_id": "F-auto-01",
            "resource_ref": "BUCKET_BACKUP",
            "ops": [{"op": "set_attr", "attr": "block_public_acls", "value": True}],
            "rationale_ref": "dpdp.rule6_public_exposure"
        },
        "diff": {
            "before": "block_public_acls = false",
            "after": "+ block_public_acls = true"
        },
        "privacy_receipt_id": "rcpt-F-auto-01"
    },
    {
        "finding_id": "F-auto-02",
        "rule_id": "dpdp.rule6_encryption",
        "rule_title": "Rule 6 Encryption",
        "title": "Enable S3 bucket default TLS 1.2+ enforcement",
        "resource_id": "BUCKET_ALL",
        "resource_type": "AWSS3BucketPolicy",
        "severity": "MEDIUM",
        "status": "APPLIED",
        "auto_apply_status": "APPLIED",
        "m2_confidence": None,
        "confidence": "n/a",
        "threshold": 0.95,
        "conformal_threshold": 0.95,
        "certified": False,
        "reason": "Approved and applied by a human reviewer. Non-destructive TLS policy. M2 confidence pending calibration.", "approved_by": "human_reviewer",
        "escalated": False,
        "tier_used": "T0",
        "generator_model": "deterministic_template",
        "latency_ms": 0.3,
        "cost": 1,
        "patch_ir": {
            "finding_id": "F-auto-02",
            "resource_ref": "BUCKET_ALL",
            "ops": [{"op": "enforce_ssl", "attr": "aws:SecureTransport", "value": "true"}],
            "rationale_ref": "dpdp.rule6_encryption"
        },
        "diff": {
            "before": "# Unencrypted HTTP access permitted",
            "after": "+ condition {\n+   test     = \"Bool\"\n+   variable = \"aws:SecureTransport\"\n+   values   = [\"false\"]\n+ }"
        },
        "privacy_receipt_id": "rcpt-F-auto-02"
    },
    {
        "finding_id": "F-auto-03",
        "rule_id": "cis.cloudtrail_validation",
        "rule_title": "CIS 3.2 CloudTrail validation",
        "title": "Enable multi-region trail log file validation",
        "resource_id": "TRAIL_ROOT",
        "resource_type": "AWSCloudTrail",
        "severity": "LOW",
        "status": "APPLIED",
        "auto_apply_status": "APPLIED",
        "m2_confidence": None,
        "confidence": "n/a",
        "threshold": 0.95,
        "conformal_threshold": 0.95,
        "certified": False,
        "reason": "Approved and applied by a human reviewer. Audit-only change. M2 confidence pending calibration.", "approved_by": "human_reviewer",
        "escalated": False,
        "tier_used": "T0",
        "generator_model": "deterministic_template",
        "latency_ms": 0.5,
        "cost": 1,
        "patch_ir": {
            "finding_id": "F-auto-03",
            "resource_ref": "TRAIL_ROOT",
            "ops": [{"op": "set_attr", "attr": "enable_log_file_validation", "value": True}],
            "rationale_ref": "cis.cloudtrail_validation"
        },
        "diff": {
            "before": "enable_log_file_validation = false",
            "after": "+ enable_log_file_validation = true"
        },
        "privacy_receipt_id": "rcpt-F-auto-03"
    }
]

INITIAL_COMPLIANCE = [
    {
        "rule_id": "dpdp.rule6_encryption",
        "name": "Rule 6 Encryption (KMS / TLS)",
        "score_pct": 78,
        "failing_count": 2,
        "violations_count": 2,
        "review_count": 1,
        "status": "WARNING",
        "is_visibility_flag": False,
        "category": "Data Security & Storage",
        "description": "Section 8 reasonable security safeguards: Enforce AES-256 or KMS customer-managed key encryption for personal data at rest and TLS 1.2+ in transit.",
        "finding_ids": ["F-e490fa21", "F-5522cc33", "F-auto-02"]
    },
    {
        "rule_id": "dpdp.rule6_public_exposure",
        "name": "Rule 6 Public Access Restrictions",
        "score_pct": 68,
        "failing_count": 2,
        "violations_count": 2,
        "review_count": 0,
        "status": "FAIL",
        "is_visibility_flag": False,
        "category": "Access Control",
        "description": "Zero unauthorized citizen data leakage: S3 buckets storing PII must enforce full public access block and disable wildcards.",
        "finding_ids": ["F-b42cc0f7", "F-712ca891", "F-auto-01"]
    },
    {
        "rule_id": "dpdp.rule7_logging",
        "name": "Rule 6a/7 Forensic Audit Logging",
        "score_pct": 82,
        "failing_count": 1,
        "violations_count": 1,
        "review_count": 0,
        "status": "PASS",
        "is_visibility_flag": False,
        "category": "Auditing & Traceability",
        "description": "Mandatory breach notification readiness: CloudTrail multi-region management and S3 data events must record all citizen data access.",
        "finding_ids": ["F-2309aa11", "F-auto-03"]
    },
    {
        "rule_id": "dpdp.rule8_retention",
        "name": "Rule 8 Data Minimization & Retention",
        "score_pct": 85,
        "failing_count": 1,
        "violations_count": 1,
        "review_count": 0,
        "status": "PASS",
        "is_visibility_flag": False,
        "category": "Lifecycle Governance",
        "description": "Purpose limitation and timely erasure: S3 lifecycle rules must delete or archive logs and temporary tokens once processing completes.",
        "finding_ids": ["F-4411bb22"]
    },
    {
        "rule_id": "dpdp.rule15_residency",
        "name": "Rule 15 Data Residency (Mumbai ap-south-1)",
        "score_pct": None,
        "failing_count": 0,
        "violations_count": 0,
        "review_count": 1,
        "status": "FLAGGED",
        "is_visibility_flag": True,
        "category": "Geographic Sovereignty",
        "description": "Visibility Flag: Primary citizen data residency is pinned to AWS ap-south-1 (Mumbai). 1 cross-border replication configuration flagged for review.",
        "finding_ids": ["F-7744ee55"],
        "residency": {
            "home_region": "ap-south-1 (Mumbai, India)",
            "cross_border_resources": ["swasthya-us-mirror (us-east-1)"]
        }
    }
]

# Sample workspace (hosted preview only): how many sample resources each rule checks, so scores use the
# same formula as real scans (share of checked resources with no open finding).
for _rule in INITIAL_COMPLIANCE:
    _rule.setdefault("checked_count", {
        "dpdp.rule6_encryption": 9,
        "dpdp.rule6_public_exposure": 9,
        "dpdp.rule7_logging": 6,
        "dpdp.rule8_retention": 7,
    }.get(_rule["rule_id"]))

INITIAL_INTERDICTION = {
    "budget": 3,
    "baseline_likelihood": 0.906,
    "residual_likelihood": 0.586,
    "selected_findings": ["F-b42cc0f7", "F-893de412", "F-6633dd44"],
    "edges_interdicted": [
        {
            "source": "arn:aws:iam::123456789012:policy/admin-policy-stmt",
            "target": "arn:aws:s3:::customer-data"
        },
        {
            "source": "arn:aws:iam::123456789012:user/developer-raynor",
            "target": "arn:aws:iam::123456789012:key/dev-access-key"
        },
        {
            "source": "arn:aws:iam::123456789012:key/dev-access-key",
            "target": "arn:aws:ec2:ap-south-1:123456789012:security-group/sg-bastion"
        }
    ],
    "cost_spent": 3,
    "attacker_shortest_path_cost": 5.8,
    "baseline_path_cost": 1.2,
    "selected_fixes": [
        {
            "rank": 1,
            "finding_id": "F-b42cc0f7",
            "title": "Restrict public access to swasthya-citizen-health-records",
            "rule_id": "dpdp.rule6_public_exposure",
            "resource_id": "BUCKET_1",
            "edge_cut": "admin-policy-stmt -> customer-data",
            "marginal_reduction": 0.186
        },
        {
            "rank": 2,
            "finding_id": "F-893de412",
            "title": "Rotate compromised access keys for developer-raynor",
            "rule_id": "cis.iam_key_rotation",
            "resource_id": "KEY_1",
            "edge_cut": "developer-raynor -> dev-access-key",
            "marginal_reduction": 0.094
        },
        {
            "rank": 3,
            "finding_id": "F-6633dd44",
            "title": "Restrict CIDR block 0.0.0.0/0 on bastion ingress",
            "rule_id": "cis.sg_ingress_ssh",
            "resource_id": "SG_1",
            "edge_cut": "dev-access-key -> bastion-sg",
            "marginal_reduction": 0.040
        }
    ],
    "pareto_curve": [
        {"budget": 0, "residual": 0.906, "naive_residual": 0.906, "stackelberg_residual": 0.906},
        {"budget": 1, "residual": 0.720, "naive_residual": 0.785, "stackelberg_residual": 0.730},
        {"budget": 2, "residual": 0.626, "naive_residual": 0.710, "stackelberg_residual": 0.635},
        {"budget": 3, "residual": 0.586, "naive_residual": 0.665, "stackelberg_residual": 0.590},
        {"budget": 4, "residual": 0.442, "naive_residual": 0.590, "stackelberg_residual": 0.450},
        {"budget": 5, "residual": 0.380, "naive_residual": 0.520, "stackelberg_residual": 0.395},
        {"budget": 6, "residual": 0.310, "naive_residual": 0.480, "stackelberg_residual": 0.320},
        {"budget": 7, "residual": 0.275, "naive_residual": 0.450, "stackelberg_residual": 0.290},
        {"budget": 8, "residual": 0.248, "naive_residual": 0.425, "stackelberg_residual": 0.265},
        {"budget": 9, "residual": 0.228, "naive_residual": 0.405, "stackelberg_residual": 0.245},
        {"budget": 10, "residual": 0.212, "naive_residual": 0.390, "stackelberg_residual": 0.230}
    ],
}

_DEMO_FIX_LADDER = [
    {
        "rank": 1,
        "finding_id": "F-b42cc0f7",
        "title": "Restrict public access to swasthya-citizen-health-records",
        "rule_id": "dpdp.rule6_public_exposure",
        "resource_id": "BUCKET_1",
        "edge_cut": "admin-policy-stmt -> customer-data",
        "marginal_reduction": 0.186,
        "edge": {"source": "arn:aws:iam::123456789012:policy/admin-policy-stmt", "target": "arn:aws:s3:::customer-data"},
        "cost": 1,
    },
    {
        "rank": 2,
        "finding_id": "F-893de412",
        "title": "Rotate compromised access keys for developer-raynor",
        "rule_id": "cis.iam_key_rotation",
        "resource_id": "KEY_1",
        "edge_cut": "developer-raynor -> dev-access-key",
        "marginal_reduction": 0.094,
        "edge": {"source": "arn:aws:iam::123456789012:user/developer-raynor", "target": "arn:aws:iam::123456789012:key/dev-access-key"},
        "cost": 1,
    },
    {
        "rank": 3,
        "finding_id": "F-6633dd44",
        "title": "Restrict CIDR block 0.0.0.0/0 on bastion ingress",
        "rule_id": "cis.sg_ingress_ssh",
        "resource_id": "SG_1",
        "edge_cut": "dev-access-key -> bastion-sg",
        "marginal_reduction": 0.040,
        "edge": {"source": "arn:aws:iam::123456789012:key/dev-access-key", "target": "arn:aws:ec2:ap-south-1:123456789012:security-group/sg-bastion"},
        "cost": 1,
    },
    {
        "rank": 4,
        "finding_id": "F-712ca891",
        "title": "Turn on object versioning for swasthya-customer-kyc-docs",
        "rule_id": "dpdp.rule6_versioning",
        "resource_id": "BUCKET_1",
        "edge_cut": "prod-read-role -> customer-data",
        "marginal_reduction": 0.144,
        "edge": {"source": "arn:aws:iam::123456789012:role/prod-read-role", "target": "arn:aws:s3:::customer-data"},
        "cost": 1,
    },
    {
        "rank": 5,
        "finding_id": "F-2309aa11",
        "title": "Enable CloudTrail S3 Data Events for Citizen PII Audit",
        "rule_id": "dpdp.rule7_logging",
        "resource_id": "TRAIL_1",
        "edge_cut": "app-deployer-role -> admin-policy-stmt",
        "marginal_reduction": 0.062,
        "edge": {"source": "arn:aws:iam::123456789012:role/app-deployer-role", "target": "arn:aws:iam::123456789012:policy/admin-policy-stmt"},
        "cost": 1,
    },
    {
        "rank": 6,
        "finding_id": "F-4411bb22",
        "title": "Enforce 180-Day Lifecycle Retention for DPDP Compliance",
        "rule_id": "dpdp.rule8_retention",
        "resource_id": "BUCKET_LOGS",
        "edge_cut": "ec2-runner-role -> admin-policy-stmt",
        "marginal_reduction": 0.070,
        "edge": {"source": "arn:aws:iam::123456789012:role/ec2-runner-role", "target": "arn:aws:iam::123456789012:policy/admin-policy-stmt"},
        "cost": 1,
    },
    {
        "rank": 7,
        "finding_id": "F-5522cc33",
        "title": "Enforce KMS customer-managed key for RDS PostgreSQL",
        "rule_id": "dpdp.rule6a_rds",
        "resource_id": "RDS_1",
        "edge_cut": "sg-bastion -> ec2-runner-role",
        "marginal_reduction": 0.035,
        "edge": {"source": "arn:aws:ec2:ap-south-1:123456789012:security-group/sg-bastion", "target": "arn:aws:iam::123456789012:role/ec2-runner-role"},
        "cost": 1,
    },
    {
        "rank": 8,
        "finding_id": "F-e490fa21",
        "title": "Enable KMS CMK encryption on swasthya-customer-kyc-docs",
        "rule_id": "dpdp.rule6_encryption",
        "resource_id": "BUCKET_1",
        "edge_cut": "dev-access-key -> app-deployer-role",
        "marginal_reduction": 0.027,
        "edge": {"source": "arn:aws:iam::123456789012:key/dev-access-key", "target": "arn:aws:iam::123456789012:role/app-deployer-role"},
        "cost": 1,
    },
    {
        "rank": 9,
        "finding_id": "F-7744ee55",
        "title": "Review Cross-Region Replication from Mumbai (ap-south-1) to us-east-1",
        "rule_id": "dpdp.rule15_residency",
        "resource_id": "BUCKET_REP",
        "edge_cut": "admin-policy-stmt -> prod-read-role",
        "marginal_reduction": 0.020,
        "edge": {"source": "arn:aws:iam::123456789012:policy/admin-policy-stmt", "target": "arn:aws:iam::123456789012:role/prod-read-role"},
        "cost": 1,
    },
    {
        "rank": 10,
        "finding_id": "F-auto-01",
        "title": "Block public ACLs on backup archive",
        "rule_id": "dpdp.rule6_public_exposure",
        "resource_id": "BUCKET_BACKUP",
        "edge_cut": "backup-archive -> public-acl",
        "marginal_reduction": 0.016,
        "edge": None,
        "cost": 1,
    },
]

_PATH_COSTS = {0: 1.2, 1: 3.1, 2: 4.5, 3: 5.8, 4: 6.7, 5: 7.4, 6: 8.3, 7: 8.9, 8: 9.4, 9: 9.9, 10: 10.5}
INITIAL_INTERDICTION["budget_table"] = {
    str(pt["budget"]): {
        "budget": pt["budget"],
        "residual_likelihood": pt["residual"],
        "selected_findings": [f["finding_id"] for f in _DEMO_FIX_LADDER[: pt["budget"]]],
        "edges_interdicted": [f["edge"] for f in _DEMO_FIX_LADDER[: pt["budget"]] if f["edge"]],
        "cost_spent": sum(f["cost"] for f in _DEMO_FIX_LADDER[: pt["budget"]]),
        "attacker_shortest_path_cost": _PATH_COSTS.get(pt["budget"], 5.8),
        "selected_fixes": [
            {k: v for k, v in f.items() if k not in ("edge", "cost")}
            for f in _DEMO_FIX_LADDER[: pt["budget"]]
        ],
    }
    for pt in INITIAL_INTERDICTION["pareto_curve"]
}


def _slice_interdiction_for_budget(interdiction: Dict[str, Any], budget: int) -> Dict[str, Any]:
    b = max(0, min(10, int(budget)))
    inter = copy.deepcopy(interdiction)
    inter["budget"] = b
    table = inter.get("budget_table") or {}
    entry = table.get(str(b))
    if isinstance(entry, dict):
        for key in (
            "residual_likelihood",
            "selected_findings",
            "edges_interdicted",
            "cost_spent",
            "attacker_shortest_path_cost",
            "selected_fixes",
            "joint_reduction",
        ):
            if key in entry:
                inter[key] = copy.deepcopy(entry[key])
    else:
        matched_point = next((p for p in inter.get("pareto_curve", []) if p["budget"] == b), None)
        if matched_point:
            inter["residual_likelihood"] = matched_point["residual"]
        if isinstance(inter.get("selected_fixes"), list):
            inter["selected_fixes"] = inter["selected_fixes"][:b]
    base = inter.get("baseline_likelihood")
    res = inter.get("residual_likelihood")
    if isinstance(base, (int, float)) and isinstance(res, (int, float)) and not (
        isinstance(entry, dict) and "joint_reduction" in entry
    ):
        inter["joint_reduction"] = round(max(0.0, float(base) - float(res)), 4)
    inter.setdefault("metric", "modeled_exposure")
    inter.pop("budget_table", None)
    return inter

INITIAL_RECEIPTS = [
    {
        "receipt_id": "rcpt-F-b42cc0f7",
        "finding_id": "F-b42cc0f7",
        "timestamp": "2026-11-21T10:45:12.384Z",
        "rule_id": "dpdp.rule6_public_exposure",
        "projected_fields": {
            "resource_ref": "BUCKET_1",
            "rule_id": "dpdp.rule6_public_exposure",
            "account_id": "SCRUBBED_ACCOUNT_1234",
            "block_public_acls": False,
            "block_public_policy": False
        },
        "tokens": {
            "RESOURCE_ID": "arn:aws:s3:::swasthya-citizen-health-records -> BUCKET_1",
            "ACCOUNT_ID": "123456789012 -> SCRUBBED_ACCOUNT_1234",
            "PII_DATA": "aadhaar 4532 8912 0019 -> [PII_MASKED]"
        },
        "scrub_result": {
            "presidio_hits": 1,
            "secret_scan_hits": 1
        },
        "tier_used": "T1 (Local Ollama argus-m1-sft)",
        "leaked_to_network": False
    },
    {
        "receipt_id": "rcpt-F-893de412",
        "finding_id": "F-893de412",
        "timestamp": "2026-11-21T10:45:12.510Z",
        "rule_id": "cis.iam_key_rotation",
        "projected_fields": {
            "resource_ref": "KEY_1",
            "rule_id": "cis.iam_key_rotation",
            "status": "Active"
        },
        "tokens": {
            "KEY_ID": "AKIAIOSFODNN7EXAMPLE -> [SECRET_REPLACED_HMAC]",
            "USER_ARN": "arn:aws:iam::123456789012:user/developer-raynor -> USER_1"
        },
        "scrub_result": {
            "presidio_hits": 0,
            "secret_scan_hits": 2
        },
        "tier_used": "T1 (Local Ollama argus-m1-sft)",
        "leaked_to_network": False
    },
    {
        "receipt_id": "rcpt-F-e490fa21",
        "finding_id": "F-e490fa21",
        "timestamp": "2026-11-21T10:45:12.602Z",
        "rule_id": "dpdp.rule6_encryption",
        "projected_fields": {
            "resource_ref": "BUCKET_1",
            "rule_id": "dpdp.rule6_encryption",
            "default_encryption": False
        },
        "tokens": {
            "RESOURCE_ID": "arn:aws:s3:::swasthya-customer-kyc-docs -> BUCKET_1"
        },
        "scrub_result": {
            "presidio_hits": 0,
            "secret_scan_hits": 0
        },
        "tier_used": "T3 (Security Architect Review Queue)",
        "leaked_to_network": False
    }
]

# -----------------------------------------------------------------------------
# IN-MEMORY STATE MANAGER
# -----------------------------------------------------------------------------

_HUMAN_DECISION_STATES = ("APPROVED", "APPLIED")
_REMEDIATED_STATUSES = ("PATCH_EXPORTED", "PR_OPENED", "BRANCH_CREATED")


def _finding_match_keys(finding: Dict[str, Any]) -> List[Tuple[str, str, str]]:
    """Keys used to recognise "the same finding" across two scans (rule + resource)."""
    return [("identity", str(finding.get("rule_id") or ""), digest(finding_identity(finding)))]


try:
    from local_engine.coverage import absence_is_evidence as _absence_is_evidence
    from local_engine.coverage import summarize as _coverage_summary
except Exception:  # pragma: no cover - builds without local_engine
    _absence_is_evidence = None
    _coverage_summary = None


def carry_over_findings(
    prev_findings: List[Dict[str, Any]],
    prev_verified: List[Dict[str, Any]],
    new_findings: List[Dict[str, Any]],
    *,
    scan_id: str,
    verified_at: str,
    coverage: Optional[Dict[str, Any]] = None,
    prev_coverage: Optional[Dict[str, Any]] = None,
    prev_compliance: Optional[List[Dict[str, Any]]] = None,
    prev_scan_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Merge the previous scan's state into a re-scan of the same source (mutates new_findings).

    - A finding the re-scan still reports keeps its human decision (APPROVED) and remediation status
      (PATCH_EXPORTED / PR_OPENED). It stays open: approval and export are not evidence of a fix.
    - A finding the re-scan no longer reports is closed only when the re-scan's coverage shows that the
      resource and control were actually read (local_engine.coverage.absence_is_evidence). If a person
      had acted on it, it is recorded as remediation_status VERIFIED with the evidence.
    - Otherwise the finding is carried forward as open with coverage_state "not_rechecked" and the reason,
      so a denied or failed read can never make a finding look fixed.
    - Earlier VERIFIED entries are kept unless the finding came back (regression).
    """
    index: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for nf in new_findings:
        for k in _finding_match_keys(nf):
            index.setdefault(k, nf)
    rule_of: Dict[str, str] = {}
    for rule in prev_compliance or []:
        for fid in rule.get("finding_ids") or []:
            rule_of.setdefault(str(fid), str(rule.get("rule_id")))
    new_ids = {str(nf.get("finding_id")) for nf in new_findings}
    prev_root = (prev_coverage or {}).get("root") if isinstance(prev_coverage, dict) else None

    carried = 0
    verified: List[Dict[str, Any]] = []
    not_rechecked: List[Dict[str, Any]] = []
    seen: set = set()
    for pf in prev_findings:
        if pf.get("demo_scenario"):
            continue  # sample-scenario findings are not part of any scanned source
        human = pf.get("auto_apply_status") in _HUMAN_DECISION_STATES
        remediated = pf.get("remediation_status") in _REMEDIATED_STATUSES
        acted = human or remediated
        keys = _finding_match_keys(pf)
        match = next((index[k] for k in keys if k in index), None)
        legacy_alias = not pf.get("canonical_resource_id") and any(
            new.get("canonical_resource_id") and new.get("rule_id") == pf.get("rule_id")
            and new.get("source_file") == pf.get("source_file")
            and new.get("resource_name") == pf.get("resource_name") for new in new_findings
        )
        if match is not None:
            if proposal_digest(match) != proposal_digest(pf):
                continue
            if human:
                match["auto_apply_status"] = pf["auto_apply_status"]
                match["status"] = pf.get("status") or pf["auto_apply_status"]
                if pf.get("approved_at"):
                    match["approved_at"] = pf["approved_at"]
                if pf.get("approved_proposal"):
                    match["approved_proposal"] = pf["approved_proposal"]
            if pf.get("remediation_status") and pf.get("remediation_status") != "VERIFIED":
                match["remediation_status"] = pf["remediation_status"]
                if pf.get("remediation"):
                    match["remediation"] = copy.deepcopy(pf["remediation"])
            if acted:
                carried += 1
            continue
        if any(k in seen for k in keys):
            continue
        seen.update(keys)
        if legacy_alias:
            ok, why = False, "legacy resource identity needs reconciliation against current inventory"
        elif _absence_is_evidence is not None:
            ok, why = _absence_is_evidence(coverage, pf, previous_root=prev_root)
        else:
            ok, why = False, "coverage checks are unavailable in this build"
        if ok:
            if acted:
                v = copy.deepcopy(pf)
                for transient in ("coverage_state", "coverage_reason"):
                    v.pop(transient, None)
                v["previous_remediation_status"] = pf.get("remediation_status")
                v["remediation_status"] = "VERIFIED"
                v["verified_at"] = verified_at
                v["verified_by_scan_id"] = scan_id
                v["verification_evidence"] = why
                v["verification_basis"] = ("configuration_observed" if (coverage or {}).get("source_type") == "aws"
                                           else "iac_configuration_observed")
                v["deployment_attributed"] = False
                v["compliance_rule_id"] = pf.get("compliance_rule_id") or rule_of.get(str(pf.get("finding_id")))
                verified.append(v)
            continue
        c = copy.deepcopy(pf)
        c["coverage_state"] = "not_rechecked"
        c["coverage_reason"] = why
        c.setdefault("last_seen_scan_id", prev_scan_id)
        c["compliance_rule_id"] = pf.get("compliance_rule_id") or rule_of.get(str(pf.get("finding_id")))
        fid = str(c.get("finding_id"))
        if fid in new_ids:
            c.setdefault("original_finding_id", fid)
            n = 2
            while f"{fid}-prev{n if n > 2 else ''}" in new_ids:
                n += 1
            c["finding_id"] = f"{fid}-prev{n if n > 2 else ''}"
        new_ids.add(str(c["finding_id"]))
        not_rechecked.append(c)
    new_findings.extend(not_rechecked)
    newly_verified = len(verified)
    for old in prev_verified or []:
        keys = _finding_match_keys(old)
        if any(k in index for k in keys) or any(k in seen for k in keys):
            continue
        verified.append(old)
        seen.update(keys)
    return {
        "carried_over": carried,
        "newly_verified": newly_verified,
        "verified": verified,
        "not_rechecked": len(not_rechecked),
        "not_rechecked_findings": [
            {"finding_id": c["finding_id"], "compliance_rule_id": c.get("compliance_rule_id"), "reason": c["coverage_reason"]}
            for c in not_rechecked
        ],
    }


def finding_lifecycle(f: Dict[str, Any]) -> Dict[str, Any]:
    """The three separate meanings of "verified", plus the one label the dashboard shows.

    gate:   did the drafted fix pass the verification gate (OPA + graph + intent + principals)? This is a
            check of a candidate against simulated attributes, not of the deployed system.
    patch:  was a Terraform patch rendered and checked to apply cleanly against the source?
    rescan: did a re-scan that covered the resource confirm the finding is gone?
    """
    gate_status = str(f.get("gate_status") or "").lower()
    gate = "passed" if gate_status in ("pass", "passed", "ok", "verified") else (
        "failed" if gate_status in ("fail", "failed", "rejected") else "not_run"
    )
    rem = f.get("remediation") or {}
    rstat = f.get("remediation_status")
    if rstat in _REMEDIATED_STATUSES:
        patch = "validated" if rem.get("applies_cleanly") else "exported_unvalidated"
    else:
        patch = "not_exported"
    if rstat == "VERIFIED":
        rescan, label = "confirmed", "Fixed (confirmed by re-scan)"
    elif f.get("coverage_state") == "not_rechecked":
        rescan, label = "not_rechecked", "Open (last re-scan could not check it)"
    elif rstat == "PR_OPENED":
        rescan, label = "pending", "Pull request opened, awaiting verification"
    elif rstat == "BRANCH_CREATED":
        rescan, label = "pending", "Fix branch created, awaiting verification"
    elif rstat == "PATCH_EXPORTED":
        rescan, label = "pending", "Patch exported, awaiting verification"
    elif f.get("auto_apply_status") in ("APPROVED", "APPLIED"):
        rescan, label = "pending", "Approved, awaiting verification"
    elif f.get("auto_apply_status") == "ESCALATED":
        rescan, label = "pending", "Escalated for expert review"
    else:
        rescan, label = "pending", "Open, needs review"
    return {
        "state": "closed" if rstat == "VERIFIED" else "open",
        "label": label,
        "verification": {"gate": gate, "patch": patch, "rescan": rescan},
    }


def _with_lifecycle(f: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(f)
    out["review_digest"] = proposal_digest(f)
    out["lifecycle"] = finding_lifecycle(f)
    if f.get("source_file") and f.get("source") != "live":
        from local_engine.workflow_repairs import OPERATIONS

        if f.get("rule_id") in OPERATIONS:
            out["workflow_repair_profile"] = "ollama"
    return out


def _audit_chain_hash(prev: str, at: str, kind: str, finding_id: Optional[str], actor: str, payload_json: str) -> str:
    """Same chain rule as LocalStateStore.append_audit, for the in-memory fallback."""
    import hashlib

    blob = json.dumps([prev, at, kind, finding_id, actor, payload_json], separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


_PRODUCT_VERSION_CACHE: Dict[str, str] = {}


def _product_version() -> str:
    """Latest version in releases/manifest.json, or "dev" when the manifest is absent."""
    if "v" in _PRODUCT_VERSION_CACHE:
        return _PRODUCT_VERSION_CACHE["v"]
    version = "dev"
    try:
        manifest = Path(__file__).resolve().parent.parent / "releases" / "manifest.json"
        if manifest.is_file():
            data = json.loads(manifest.read_text(encoding="utf-8"))
            version = str(data.get("latest_version") or data.get("version") or "dev")
    except Exception:
        version = "dev"
    _PRODUCT_VERSION_CACHE["v"] = version
    return version


def _remote_tier_enabled() -> bool:
    """True only when the deployer opted in to the remote model tier (ARGUS_T2_ENABLED=true)."""
    try:
        from remediate import remote_opt
        return bool(remote_opt.enabled())
    except Exception:
        return False


def _data_handling_note(mode: str) -> str:
    """What leaves the machine, stated as behaviour rather than as a guarantee."""
    if mode != "local_agent":
        return "Hosted preview: fictional sample data only. It does not scan any account or repository."
    note = ("Scans and fix drafting run on this machine. The agent contacts AWS (read-only), the Git hosts you "
            "name and Ollama on localhost, and sends no telemetry.")
    if _remote_tier_enabled():
        note += " The remote model tier is ON: scrubbed, tokenised records may be sent to the configured endpoint."
    return note


def trust_status_payload(*, include_breaker: bool = True) -> Dict[str, Any]:
    """M2 + drift-breaker state for the console: autonomy ON/OFF, the banner, and why."""
    if get_trust_engine is None:
        out: Dict[str, Any] = {"autonomy": "OFF", "certified": False, "banner": UNCERTIFIED_BANNER,
                               "problems": ["Phase 7 trust layer unavailable in this build"]}
    else:
        try:
            out = get_trust_engine().status()
        except Exception as exc:
            out = {"autonomy": "OFF", "certified": False, "banner": UNCERTIFIED_BANNER,
                   "problems": [f"trust engine failed to load ({type(exc).__name__})"]}
    if include_breaker:
        try:
            out["breaker"] = default_breaker().snapshot() if default_breaker else {"state": "OPEN"}
        except Exception:
            out["breaker"] = {"state": "OPEN", "history": [{"event": "breaker state unreadable: open (fail closed)"}]}
    return out


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


EMPTY_INTERDICTION: Dict[str, Any] = {
    "budget": 3,
    "baseline_likelihood": 0.0,
    "residual_likelihood": 0.0,
    "joint_reduction": 0.0,
    "selected_findings": [],
    "edges_interdicted": [],
    "cost_spent": 0,
    "attacker_shortest_path_cost": 0.0,
    "baseline_path_cost": 0.0,
    "selected_fixes": [],
    "pareto_curve": [],
    "metric": "modeled_exposure",
}


def _resource_key(f: Dict[str, Any]) -> str:
    return str(f.get("resource_address") or f.get("resource_name") or f.get("resource_id") or f.get("finding_id"))


class StateManager:
    def __init__(self, persist_store: Optional[Any] = None):
        self._lock = threading.RLock()
        self._mem_marks: Dict[str, Dict[str, Optional[bool]]] = {}
        self._mem_scan_params: Optional[Dict[str, Any]] = None
        # Phase 7: audit log + approval queue fall back to memory when there is no SQLite store
        self._mem_audit: List[Dict[str, Any]] = []
        self._mem_queue: Dict[str, Dict[str, Any]] = {}
        self.remediation_ctx: Dict[str, Any] = {}
        self.trust_records: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        self.last_iam_guard: Optional[Dict[str, Any]] = None
        self._wf_cache: Dict[str, Any] = {}
        self._init_scan_meta()
        self.store = persist_store
        if self.store is None and get_runtime_mode() == "local_agent" and LOCAL_ENGINE_AVAILABLE and LocalStateStore:
            try:
                self.store = LocalStateStore()
            except Exception:
                self.store = None
        if self.store is not None:
            saved = self.store.load()
            if saved and saved.get("source_mode", "demo_seed") == "demo_seed" and get_runtime_mode() == "local_agent":
                saved = None  # an older build saved the sample workspace locally: start clean instead
            if saved:
                self.findings = saved.get("findings", copy.deepcopy(INITIAL_FINDINGS))
                self.compliance = saved.get("compliance", copy.deepcopy(INITIAL_COMPLIANCE))
                self.interdiction = saved.get("interdiction", copy.deepcopy(INITIAL_INTERDICTION))
                self.graph = saved.get("graph", copy.deepcopy(INITIAL_GRAPH))
                self.receipts = saved.get("receipts", copy.deepcopy(INITIAL_RECEIPTS))
                self.scan_id = saved.get("scan_id", "scan-swasthya-mumbai-042")
                self.scanned_time = saved.get("scanned_time", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
                self.tenant = saved.get("tenant", {})
                self.source_mode = saved.get("source_mode", "demo_seed")
                self.inventory = list(saved.get("inventory") or [])
                self.scan_warnings = list(saved.get("scan_warnings") or [])
                self.account_ids = list(saved.get("account_ids") or [])
                self.regions = list(saved.get("regions") or [])
                self.crown_jewel_source = saved.get("crown_jewel_source")
                self.verified_findings = list(saved.get("verified_findings") or [])
                self.last_iam_guard = saved.get("last_iam_guard")
                self.scan_key = saved.get("scan_key")
                self.coverage = saved.get("coverage")
                self.repo_meta = saved.get("repo_meta")
                self.last_scan = saved.get("last_scan") or self._derive_last_scan()
                self.recalculate()
                return
        self.reset()

    def _init_scan_meta(self) -> None:
        """Fields that describe the last real scan (empty while showing sample data)."""
        self.inventory: List[Dict[str, Any]] = []
        self.scan_warnings: List[str] = []
        self.account_ids: List[str] = []
        self.regions: List[str] = []
        self.crown_jewel_source: Optional[str] = None
        self.verified_findings: List[Dict[str, Any]] = []
        self.last_scan: Optional[Dict[str, Any]] = None
        self.scan_key: Optional[str] = None
        self.coverage: Optional[Dict[str, Any]] = None
        self.repo_meta: Optional[Dict[str, Any]] = None

    def current_workspace_id(self) -> str:
        if get_runtime_mode() != "local_agent":
            return "showcase"
        if self.scan_key:
            return digest(self.scan_key)
        return "local-uninitialized"

    def workflow_coordinator(self) -> Optional[Any]:
        if not WORKFLOW_AVAILABLE or WorkflowStore is None or WorkflowCoordinator is None:
            return None
        db_path = None
        if self.store is not None and hasattr(self.store, "db_path"):
            db_path = Path(self.store.db_path)
        elif get_state_db_path is not None:
            db_path = Path(get_state_db_path())
        if db_path is None:
            return None
        key = str(db_path)
        with self._lock:
            coord = self._wf_cache.get(key)
            if coord is None:
                coord = WorkflowCoordinator(WorkflowStore(db_path))
                self._wf_cache[key] = coord
            return coord

    def _derive_last_scan(self) -> Optional[Dict[str, Any]]:
        """Older saved workspaces have no last_scan block; rebuild it from the scan fields."""
        if getattr(self, "source_mode", "demo_seed") in ("demo_seed", "none", None, ""):
            return None
        return {
            "scan_id": self.scan_id,
            "scanned_at": self.scanned_time,
            "source_type": self.source_mode,
            "target": "",
            "account_ids": list(self.account_ids),
            "regions": list(self.regions or [self.tenant.get("region", "ap-south-1")]),
        }

    def _persist(self):
        with self._lock:
            if self.store is not None:
                try:
                    self.store.save(
                        {
                            "findings": self.findings,
                            "compliance": self.compliance,
                            "interdiction": self.interdiction,
                            "graph": self.graph,
                            "receipts": self.receipts,
                            "scan_id": self.scan_id,
                            "scanned_time": self.scanned_time,
                            "tenant": self.tenant,
                            "source_mode": getattr(self, "source_mode", "demo_seed"),
                            "inventory": self.inventory,
                            "scan_warnings": self.scan_warnings,
                            "account_ids": self.account_ids,
                            "regions": self.regions,
                            "crown_jewel_source": self.crown_jewel_source,
                            "verified_findings": self.verified_findings,
                            "last_scan": self.last_scan,
                            "last_iam_guard": self.last_iam_guard,
                            "scan_key": self.scan_key,
                            "coverage": self.coverage,
                            "repo_meta": self.repo_meta,
                        },
                        source_mode=getattr(self, "source_mode", "demo_seed"),
                    )
                except Exception:
                    pass

    # ------------------------------------------------------------------ data source
    def has_live_scan(self) -> bool:
        return self.last_scan is not None and getattr(self, "source_mode", "demo_seed") not in ("demo_seed", "none")

    def data_source(self) -> str:
        """showcase (hosted preview sample data) | live_scan | none (local agent, no scan yet)."""
        if get_runtime_mode() != "local_agent":
            return "showcase"
        return "live_scan" if self.has_live_scan() else "none"

    def last_scan_info(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self.last_scan) if self.has_live_scan() else None

    # ------------------------------------------------------------------ marks & scan params
    def get_marks(self) -> Dict[str, Dict[str, Optional[bool]]]:
        if self.store is not None and hasattr(self.store, "get_node_marks"):
            try:
                return self.store.get_node_marks()
            except Exception:
                pass
        with self._lock:
            return copy.deepcopy(self._mem_marks)

    def set_mark(self, node_id: str, crown_jewel: Optional[bool], entry: Optional[bool]) -> Dict[str, Dict[str, Optional[bool]]]:
        stored = False
        if self.store is not None and hasattr(self.store, "set_node_mark"):
            try:
                self.store.set_node_mark(node_id, crown_jewel, entry)
                stored = True
            except Exception:
                stored = False
        if not stored:
            with self._lock:
                if crown_jewel is None and entry is None:
                    self._mem_marks.pop(node_id, None)
                else:
                    self._mem_marks[node_id] = {"crown_jewel": crown_jewel, "entry": entry}
        # Reflect the override on the current graph straight away; the re-scan recomputes paths.
        with self._lock:
            for node in self.graph.get("nodes", []):
                if node.get("id") == node_id:
                    if crown_jewel is not None:
                        node["isCrownJewel"] = bool(crown_jewel)
                    if entry is not None:
                        node["isEntry"] = bool(entry)
                    node["userMarks"] = {"crown_jewel": crown_jewel, "entry": entry}
            self._persist()
        return self.get_marks()

    def save_scan_params(self, kind: str, params: Dict[str, Any]) -> None:
        if self.store is not None and hasattr(self.store, "save_scan_params"):
            try:
                self.store.save_scan_params(kind, params)
                return
            except Exception:
                pass
        with self._lock:
            self._mem_scan_params = {"kind": kind, "params": copy.deepcopy(params), "saved_at": _now_iso()}

    def load_scan_params(self) -> Optional[Dict[str, Any]]:
        if self.store is not None and hasattr(self.store, "load_scan_params"):
            try:
                saved = self.store.load_scan_params()
                if saved:
                    return saved
            except Exception:
                pass
        with self._lock:
            return copy.deepcopy(self._mem_scan_params)

    def record_iam_guard(self, result: Dict[str, Any]) -> None:
        with self._lock:
            self.last_iam_guard = dict(result, checked_at=_now_iso())
            self._persist()

    # ------------------------------------------------------------------ findings helpers
    def _normalize_findings(self) -> None:
        for f in self.findings:
            if isinstance(f, dict):
                f.setdefault("remediation_status", None)

    # ------------------------------------------------------------------ Phase 7: audit log, queue, trust records
    def audit_append(self, kind: str, payload: Dict[str, Any], *, finding_id: Optional[str] = None,
                     actor: str = "argus-pipeline") -> Dict[str, Any]:
        if self.store is not None and hasattr(self.store, "append_audit"):
            try:
                return self.store.append_audit(kind, payload, finding_id=finding_id, actor=actor)
            except Exception:
                pass
        with self._lock:
            prev = self._mem_audit[-1]["hash"] if self._mem_audit else "0" * 64
            at = _now_iso()
            payload_json = json.dumps(payload, sort_keys=True, default=str)
            digest = _audit_chain_hash(prev, at, kind, finding_id, actor, payload_json)
            entry = {"seq": len(self._mem_audit) + 1, "at": at, "kind": kind, "finding_id": finding_id,
                     "actor": actor, "payload": json.loads(payload_json), "prev_hash": prev, "hash": digest}
            self._mem_audit.append(entry)
            return entry

    def audit_list(self, limit: int = 200, *, finding_id: Optional[str] = None,
                   kind: Optional[str] = None) -> List[Dict[str, Any]]:
        if self.store is not None and hasattr(self.store, "list_audit"):
            try:
                return self.store.list_audit(limit, finding_id=finding_id, kind=kind)
            except Exception:
                pass
        with self._lock:
            rows = [e for e in reversed(self._mem_audit)
                    if (not finding_id or e["finding_id"] == finding_id) and (not kind or e["kind"] == kind)]
            return copy.deepcopy(rows[: max(1, int(limit))])

    def audit_export_rows(self) -> List[Dict[str, Any]]:
        """All entries in chain order with the exact payload_json that was hashed."""
        if self.store is not None and hasattr(self.store, "export_audit"):
            try:
                return self.store.export_audit()
            except Exception:
                pass
        with self._lock:
            return [dict({k: v for k, v in e.items() if k != "payload"},
                         payload_json=json.dumps(e["payload"], sort_keys=True, default=str))
                    for e in self._mem_audit]

    def audit_verify(self, *, expect_seq: Optional[int] = None, expect_hash: Optional[str] = None) -> Dict[str, Any]:
        rows = self.audit_export_rows()
        prev = "0" * 64
        for r in rows:
            if r["prev_hash"] != prev or _audit_chain_hash(prev, r["at"], r["kind"], r["finding_id"], r["actor"],
                                                           r["payload_json"]) != r["hash"]:
                return {"ok": False, "entries": len(rows), "broken_at": r["seq"]}
            prev = r["hash"]
        out: Dict[str, Any] = {"ok": True, "entries": len(rows), "head": prev,
                               "head_seq": rows[-1]["seq"] if rows else 0}
        if expect_seq is not None or expect_hash is not None:
            match = next((r for r in rows if r["seq"] == expect_seq), None)
            matches = bool(match is not None and expect_hash and match["hash"] == expect_hash)
            out["checkpoint"] = {"seq": expect_seq, "hash": expect_hash, "matches": matches,
                                 "reason": None if match is not None else "no entry with that sequence number"}
            out["ok"] = out["ok"] and matches
        return out

    def audit_checkpoint(self) -> Dict[str, Any]:
        """The current chain head, to be recorded outside this machine (ticket, email, auditor)."""
        v = self.audit_verify()
        return {
            "head_seq": v.get("head_seq", 0),
            "head_hash": v.get("head"),
            "entries": v.get("entries", 0),
            "chain_ok": v.get("ok", False),
            "taken_at": _now_iso(),
            "how_to_use": (
                "Keep head_seq and head_hash somewhere this machine cannot change. Later, "
                "GET /api/audit-log/verify?seq=<head_seq>&hash=<head_hash> (or run verify_audit_chain.py from an "
                "audit export) confirms the log still contains that entry unchanged. The hash chain alone only "
                "shows the log is internally consistent; a recorded checkpoint is what detects a rewrite."
            ),
        }

    def _queue_upsert(self, finding_id: str, item: Dict[str, Any], route: str) -> None:
        if self.store is not None and hasattr(self.store, "upsert_queue_item"):
            try:
                self.store.upsert_queue_item(finding_id, item, route=route)
                return
            except Exception:
                pass
        with self._lock:
            cur = self._mem_queue.get(finding_id)
            now = _now_iso()
            if cur and cur["status"] != "pending":
                cur.update(item=item, route=route, updated_at=now)
            else:
                self._mem_queue[finding_id] = {"finding_id": finding_id, "queued_at": (cur or {}).get("queued_at", now),
                                               "updated_at": now, "status": "pending", "route": route, "item": item,
                                               "resolved_by": None, "resolution": None}

    def _queue_rows(self) -> Dict[str, Dict[str, Any]]:
        if self.store is not None and hasattr(self.store, "list_queue"):
            try:
                return {r["finding_id"]: r for r in self.store.list_queue(status=None, limit=5000)}
            except Exception:
                pass
        with self._lock:
            return copy.deepcopy(self._mem_queue)

    def _queue_resolve(self, finding_id: str, status: str, by: str, resolution: str = "") -> None:
        if self.store is not None and hasattr(self.store, "resolve_queue_item"):
            try:
                self.store.resolve_queue_item(finding_id, status=status, by=by, resolution=resolution)
                return
            except Exception:
                pass
        with self._lock:
            if finding_id in self._mem_queue:
                self._mem_queue[finding_id].update(status=status, resolved_by=by, resolution=resolution,
                                                   updated_at=_now_iso())

    def _queue_item(self, f: Dict[str, Any]) -> Dict[str, Any]:
        rcpt = next((r for r in self.receipts if r.get("receipt_id") == f.get("privacy_receipt_id")), None)
        keys = ("finding_id", "rule_id", "title", "resource_name", "resource_type", "resource_address", "severity",
                "source", "account_id", "region", "auto_apply_status", "tier_used", "generator_model", "gate_status",
                "gate_checks", "gate_reasons", "plain_diff", "diff", "risk_delta", "change_plan", "m2_confidence",
                "threshold_used", "top_contributors", "decision", "decision_reasons", "breaker_state", "reason",
                "privacy_receipt_id", "trust_record_id", "autonomy", "certified", "escalated")
        item = {k: copy.deepcopy(f.get(k)) for k in keys}
        item["route"] = f.get("route") or ("escalated" if f.get("escalated") else "queued")
        item["review_digest"] = proposal_digest(f)
        item["p_hat"] = f.get("m2_confidence")
        item["privacy_receipt"] = copy.deepcopy(rcpt)
        return item

    def record_remediation(self, payload: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> None:
        """After a scan: one audit entry per finding, the queue refreshed, auto-applied changes logged."""
        outcomes = payload.get("remediation_outcomes")
        if context:
            with self._lock:
                self.remediation_ctx = dict(context)
        if not outcomes:
            return
        scan_id = payload.get("scan_id")
        by_id = {f.get("finding_id"): f for f in self.findings_snapshot()}
        for o in outcomes:
            fid = o.get("finding_id")
            rec = o.get("trust_record")
            if rec and o.get("trust_record_id"):
                with self._lock:
                    self.trust_records[o["trust_record_id"]] = rec
                    while len(self.trust_records) > 5000:
                        self.trust_records.popitem(last=False)
            entry = {k: v for k, v in o.items() if k != "trust_record"}
            entry["scan_id"] = scan_id
            entry["model_sha256"] = ((rec or {}).get("context") or {}).get("model_sha256")
            self.audit_append("remediation_decision", entry, finding_id=fid)
            if o.get("route") == "auto_applied":
                self.audit_append("auto_applied", {"scan_id": scan_id, "trust_record_id": o.get("trust_record_id"),
                                                   "patch_sha": o.get("patch_sha"), "applied": o.get("applied")},
                                  finding_id=fid)
            elif fid in by_id:
                self._queue_upsert(fid, self._queue_item(by_id[fid]), o.get("route") or "queued")
        if self.store is not None and hasattr(self.store, "remove_queue_items_not_in"):
            try:
                self.store.remove_queue_items_not_in(by_id.keys())
            except Exception:
                pass
        with self._lock:
            for gone in [k for k, v in self._mem_queue.items() if k not in by_id and v["status"] == "pending"]:
                self._mem_queue.pop(gone, None)

    def approval_queue(self) -> Dict[str, Any]:
        rows = self._queue_rows()
        items = []
        with self._lock:
            self._normalize_findings()
            for f in self.findings:
                if f.get("auto_apply_status") not in ("NEEDS_APPROVAL", "ESCALATED"):
                    continue
                item = self._queue_item(f)
                row = rows.get(f["finding_id"]) or {}
                item["queued_at"] = row.get("queued_at") or self.scanned_time
                item["queue_status"] = row.get("status") or "pending"
                items.append(item)
        return {"items": items, "count": len(items),
                "queued": sum(1 for i in items if i["route"] == "queued"),
                "escalated": sum(1 for i in items if i["route"] == "escalated"),
                "autonomy": trust_status_payload(include_breaker=False)}

    def remediate_again(self, finding_id: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """POST /api/findings/{id}/remediate: one finding through the Phase 7 pipeline again."""
        if remediate_single_finding is None:
            return None, "Phase 7 pipeline unavailable in this build"
        with self._lock:
            ctx = dict(self.remediation_ctx)
            scan_at_start = self.scan_id
            original = next((f for f in self.findings if f["finding_id"] == finding_id), None)
            previous_digest = proposal_digest(original) if original else None
        raw = (ctx.get("raw_findings") or {}).get(finding_id)
        if raw is None:
            return None, "This finding has no scanner record in this session: run the scan again, then retry"
        result = remediate_single_finding(raw, graph_ctx=ctx.get("graph_ctx"), entry_ctx=ctx.get("entry_ctx"))
        entry, outcome, rcpt = result["finding"], result["outcome"], result["receipt"]
        prior_review = None
        with self._lock:
            for i, f in enumerate(self.findings):
                if f.get("finding_id") == finding_id:
                    if self.scan_id != scan_at_start or previous_digest != proposal_digest(f) or self.remediation_ctx != ctx:
                        return None, "The scan or proposal changed during drafting. Refresh and retry."
                    entry["review_context"] = copy.deepcopy(f.get("review_context"))
                    # The new draft replaces the reviewed one, so an earlier approval or export does not carry over.
                    prior_review = f.get("remediation_status") or (
                        f.get("auto_apply_status") if f.get("auto_apply_status") in ("APPROVED", "APPLIED") else None
                    )
                    self.findings[i] = entry
                    break
            else:
                return None, "The reviewed finding is no longer present. Refresh the workspace."
            self.receipts = [r for r in self.receipts if r.get("receipt_id") != rcpt["receipt_id"]] + [rcpt]
            self.recalculate()
            self._persist()
        if prior_review:
            self._queue_resolve(finding_id, "pending", by="argus-pipeline", resolution="redrafted")
            self.audit_append("redrafted", {"previous_review": prior_review,
                                            "note": "A new draft replaced the reviewed one; it needs a new review."},
                              finding_id=finding_id)
        self.record_remediation({"scan_id": self.scan_id, "remediation_outcomes": [outcome]})
        return {"finding": entry, "outcome": {k: v for k, v in outcome.items() if k != "trust_record"},
                "trust_record": outcome.get("trust_record"), "receipt": rcpt, "warnings": result["warnings"]}, None

    def findings_snapshot(self) -> List[Dict[str, Any]]:
        with self._lock:
            self._normalize_findings()
            return [_with_lifecycle(f) for f in self.findings]

    def verified_snapshot(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [_with_lifecycle(f) for f in self.verified_findings]

    def get_finding(self, finding_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            self._normalize_findings()
            found = next((f for f in self.findings if f.get("finding_id") == finding_id), None)
            return _with_lifecycle(found) if found else None

    def set_remediation_status(
        self, finding_id: str, status: str, detail: Optional[Dict[str, Any]] = None
    ) -> Optional[Dict[str, Any]]:
        with self._lock:
            target = next((f for f in self.findings if f.get("finding_id") == finding_id), None)
            if target is None:
                return None
            target["remediation_status"] = status
            rem = dict(target.get("remediation") or {})
            rem.update({k: v for k, v in (detail or {}).items()})
            rem["updated_at"] = _now_iso()
            target["remediation"] = rem
            self.recalculate()
            self._persist()
            return copy.deepcopy(target)

    def mark_workflow_approved(
        self, finding_id: str, review_approval: Optional[Dict[str, Any]] = None
    ) -> Optional[Dict[str, Any]]:
        """Sync human workflow review approval onto the finding and approval queue."""
        approval = dict(review_approval or {})
        reviewer = str(approval.get("reviewer") or "security-reviewer")
        with self._lock:
            target = next((f for f in self.findings if f.get("finding_id") == finding_id), None)
            if target is None:
                return None
            target["auto_apply_status"] = "APPROVED"
            target["status"] = "APPROVED"
            target["approved_at"] = approval.get("approved_at") or _now_iso()
            target["approved_proposal"] = approval.get("proposal_digest") or proposal_digest(target)
            target["remediation_status"] = target.get("remediation_status") or "APPROVED"
            self.recalculate()
            self._persist()
            snap = copy.deepcopy(target)
        self._queue_resolve(finding_id, "approved", reviewer, f"approved in workflow by {reviewer}")
        return snap

    def resolve_workflow_finding(
        self,
        finding_id: str,
        *,
        run: Dict[str, Any],
        verification_evidence: str,
        verification_basis: str = "pr_merged_source_verified",
        actor: str = "argus-verifier",
    ) -> Optional[Dict[str, Any]]:
        """Remove a merged/verified finding from open findings & pending approvals, recording it as VERIFIED."""
        resolved_entry: Optional[Dict[str, Any]] = None
        pub = dict(run.get("publication") or {})
        closure = dict(run.get("closure") or {})
        with self._lock:
            idx = next((i for i, f in enumerate(self.findings) if f.get("finding_id") == finding_id), None)
            if idx is not None:
                target = self.findings.pop(idx)
                resolved_entry = copy.deepcopy(target)
                rule_of = None
                for rule in self.compliance:
                    if finding_id in (rule.get("finding_ids") or []):
                        rule_of = rule.get("rule_id")
                        break
                resolved_entry.pop("coverage_state", None)
                resolved_entry.pop("coverage_reason", None)
                resolved_entry["previous_remediation_status"] = target.get("remediation_status")
                resolved_entry["remediation_status"] = "VERIFIED"
                resolved_entry["auto_apply_status"] = "APPLIED"
                resolved_entry["status"] = "VERIFIED"
                resolved_entry["verified_at"] = _now_iso()
                resolved_entry["verified_by_scan_id"] = (
                    closure.get("merge_commit_sha")
                    or pub.get("merge_commit_sha")
                    or pub.get("commit_sha")
                    or run.get("source_revision")
                )
                resolved_entry["verification_evidence"] = verification_evidence
                resolved_entry["verification_basis"] = verification_basis
                resolved_entry["workflow_run_id"] = run.get("run_id")
                resolved_entry["publication"] = pub
                resolved_entry["closure"] = closure
                if rule_of:
                    resolved_entry["compliance_rule_id"] = rule_of
                else:
                    resolved_entry["compliance_rule_id"] = target.get("compliance_rule_id") or target.get("rule_id")
                # Replace any previous verified entry for the same finding/rule
                self.verified_findings = [
                    v
                    for v in self.verified_findings
                    if v.get("finding_id") != finding_id
                ] + [resolved_entry]
                self.recalculate()
                self._persist()
        if resolved_entry is not None:
            self._queue_resolve(finding_id, "applied", actor, verification_evidence)
        return resolved_entry

    def reset_empty(self) -> None:
        """Local agent before its first scan: an empty workspace. Sample data never enters it."""
        with self._lock:
            self._init_scan_meta()
            self.remediation_ctx = {}
            self.trust_records = OrderedDict()
            self._mem_queue = {}
            self.findings = []
            self.compliance = []
            self.interdiction = copy.deepcopy(EMPTY_INTERDICTION)
            self.graph = {"nodes": [], "edges": []}
            self.receipts = []
            self.scan_id = None
            self.scanned_time = None
            self.source_mode = "none"
            self.tenant = {"status": "NO_SCAN", "region": None}

    def reset(self):
        if get_runtime_mode() == "local_agent":
            self.reset_empty()
            self._persist()
            return
        with self._lock:
            self._init_scan_meta()
            # workspace-scoped Phase 7 state; the audit log itself is append-only and is never reset
            self.remediation_ctx = {}
            self.trust_records = OrderedDict()
            self._mem_queue = {}
            self.findings = copy.deepcopy(INITIAL_FINDINGS)
            self.compliance = copy.deepcopy(INITIAL_COMPLIANCE)
            self.interdiction = copy.deepcopy(INITIAL_INTERDICTION)
            self.graph = copy.deepcopy(INITIAL_GRAPH)
            self.receipts = copy.deepcopy(INITIAL_RECEIPTS)
            self.scan_id = "scan-swasthya-mumbai-042"
            self.scanned_time = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            self.source_mode = "demo_seed"
            self.tenant = {
                "tenant_id": "tnt_in_9021",
                "tenantId": "tnt_in_9021",
                "org_name": "SwasthyaPay Technologies Pvt Ltd",
                "orgName": "SwasthyaPay Technologies Pvt Ltd",
                "aws_account_id": "987654321098",
                "awsAccountId": "987654321098",
                "region": "ap-south-1",
                "iam_role_arn": "arn:aws:iam::987654321098:role/argus-audit-role",
                "iamRoleArn": "arn:aws:iam::987654321098:role/argus-audit-role",
                "external_id": "argus-tnt-9021-mumbai",
                "externalId": "argus-tnt-9021-mumbai",
                "ollama_endpoint": "http://localhost:11434",
                "ollamaEndpoint": "http://localhost:11434",
                "status": "ACTIVE",
                "sample": True,
                **self._workspace_counts(),
                "connected_at": "2026-11-21T10:00:00Z",
                "connectedAt": "2026-11-21T10:00:00Z"
            }
            self.recalculate()
            self._persist()

    def apply_scan_payload(
        self,
        payload: Dict[str, Any],
        org_name: Optional[str] = None,
        region: str = "ap-south-1",
        *,
        carry_over: bool = False,
        scan_key: Optional[str] = None,
        rescan_of: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Replace the workspace with a pipeline result.

        carry_over=True (re-scan of the same source) keeps human decisions on findings that
        still exist and records fixed ones as VERIFIED. Returns carry-over statistics.
        """
        with self._lock:
            new_findings = copy.deepcopy(payload.get("findings", []))
            for f in new_findings:
                if isinstance(f, dict):
                    f.setdefault("remediation_status", None)
                    f["review_context"] = {**(f.get("review_context") or {}), "workspace": digest(scan_key)}
            new_scan_id = payload.get("scan_id", f"scan-local-{int(time.time())}")
            new_coverage = payload.get("coverage") if isinstance(payload.get("coverage"), dict) else None
            stats: Dict[str, Any] = {"carried_over": 0, "newly_verified": 0, "not_rechecked": 0}
            carried_forward: List[Dict[str, Any]] = []
            if carry_over and self.has_live_scan():
                self._normalize_findings()
                merged = carry_over_findings(
                    self.findings,
                    self.verified_findings,
                    new_findings,
                    scan_id=new_scan_id,
                    verified_at=_now_iso(),
                    coverage=new_coverage,
                    prev_coverage=self.coverage,
                    prev_compliance=self.compliance,
                    prev_scan_id=self.scan_id,
                )
                self.verified_findings = merged["verified"]
                carried_forward = merged["not_rechecked_findings"]
                stats = {
                    "carried_over": merged["carried_over"],
                    "newly_verified": merged["newly_verified"],
                    "not_rechecked": merged["not_rechecked"],
                }
            else:
                self.verified_findings = []
            prev_compliance = self.compliance
            self.findings = new_findings
            self.coverage = new_coverage
            self.compliance = copy.deepcopy(payload.get("compliance", []))
            for cf in carried_forward:  # findings the re-scan could not check still count against their rule
                rid = cf.get("compliance_rule_id")
                rule = next((r for r in self.compliance if r.get("rule_id") == rid), None)
                if rule is None and rid:
                    # The re-scan reported no row for this rule; keep the previous definition so the
                    # unchecked finding is still counted instead of silently dropping out of the score.
                    prev_rule = next((r for r in prev_compliance or [] if r.get("rule_id") == rid), None)
                    if prev_rule is not None:
                        rule = copy.deepcopy(prev_rule)
                        rule["finding_ids"] = []
                        self.compliance.append(rule)
                if rule is not None and cf["finding_id"] not in (rule.get("finding_ids") or []):
                    rule.setdefault("finding_ids", []).append(cf["finding_id"])
            self.interdiction = copy.deepcopy(payload.get("interdiction", INITIAL_INTERDICTION))
            self.graph = copy.deepcopy(payload.get("graph", {"nodes": [], "edges": []}))
            self.receipts = copy.deepcopy(payload.get("receipts", []))
            self.scan_id = new_scan_id
            self.scanned_time = payload.get("scanned_time", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
            self.source_mode = payload.get("source_type", "local_scan")
            self.inventory = copy.deepcopy(payload.get("inventory") or [])
            self.scan_warnings = list(payload.get("warnings") or [])
            self.account_ids = [str(a) for a in (payload.get("account_ids") or ([payload["account_id"]] if payload.get("account_id") else [])) if a]
            self.regions = [str(r) for r in (payload.get("regions") or [region]) if r]
            self.crown_jewel_source = payload.get("crown_jewel_source")
            self.scan_key = scan_key
            self.repo_meta = copy.deepcopy(payload.get("repo_meta")) if payload.get("repo_meta") else None
            self.last_scan = {
                "scan_id": self.scan_id,
                "scanned_at": self.scanned_time,
                "source_type": self.source_mode,
                "target": str(payload.get("target", "")),
                "account_ids": list(self.account_ids),
                "regions": list(self.regions),
                "commit": (self.repo_meta or {}).get("commit_full") or (self.repo_meta or {}).get("commit"),
                "repo_url": (self.repo_meta or {}).get("repo_url"),
                "branch": (self.repo_meta or {}).get("branch"),
            }
            stats["verified_count"] = len(self.verified_findings)
            nodes_n = len(self.graph.get("nodes", []))
            edges_n = len(self.graph.get("edges", []))
            is_iac = self.source_mode in ("terraform", "tfplan")
            acct = payload.get("account_id") or ("local-tf" if is_iac else self.tenant.get("aws_account_id", "local"))
            role_display = (
                ("Local Terraform plan scanner (0-egress)" if self.source_mode == "tfplan" else "Local Terraform HCL Scanner (0-egress)")
                if is_iac
                else (payload.get("identity") or self.tenant.get("iam_role_arn", ""))
            )
            self.tenant.update(
                {
                    "org_name": org_name or f"Local Scan ({Path(str(payload.get('target', 'workspace'))).name})",
                    "orgName": org_name or f"Local Scan ({Path(str(payload.get('target', 'workspace'))).name})",
                    "aws_account_id": acct,
                    "awsAccountId": acct,
                    "iam_role_arn": role_display,
                    "iamRoleArn": role_display,
                    "region": region,
                    "nodes_discovered": nodes_n,
                    "nodesDiscovered": nodes_n,
                    "edges_discovered": edges_n,
                    "edgesDiscovered": edges_n,
                    "rules_evaluated": len(self.compliance),
                    "rulesEvaluated": len(self.compliance),
                    "status": "ACTIVE",
                    "connected_at": self.scanned_time,
                    "connectedAt": self.scanned_time,
                }
            )
            self.recalculate()
            self._persist()
            if self.store is not None:
                try:
                    try:
                        self.store.record_scan(
                            self.scan_id,
                            self.source_mode,
                            str(payload.get("target", "")),
                            len(self.findings),
                            nodes_n,
                            edges_n,
                            state="done",
                            account_ids=self.account_ids,
                            regions=self.regions,
                            warnings_count=len(self.scan_warnings),
                            resources_count=len(self.inventory),
                            rescan_of=rescan_of,
                        )
                    except TypeError:
                        # Older store without the extended history columns.
                        self.store.record_scan(
                            self.scan_id,
                            self.source_mode,
                            str(payload.get("target", "")),
                            len(self.findings),
                            nodes_n,
                            edges_n,
                        )
                except Exception:
                    pass
            return stats

    def _workspace_counts(self) -> Dict[str, Any]:
        """Node, edge and rule counts of the workspace as it is now (no fixed figures)."""
        graph = getattr(self, "graph", None) or {}
        nodes = len(graph.get("nodes", []) or [])
        edges = len(graph.get("edges", []) or [])
        rules = len(getattr(self, "compliance", None) or [])
        scored = [
            r.get("score_pct") for r in (getattr(self, "compliance", None) or [])
            if not r.get("is_visibility_flag") and isinstance(r.get("score_pct"), (int, float))
        ]
        score = int(round(sum(scored) / len(scored))) if scored else None
        return {
            "nodes_discovered": nodes, "nodesDiscovered": nodes,
            "edges_discovered": edges, "edgesDiscovered": edges,
            "rules_evaluated": rules, "rulesEvaluated": rules,
            "dpdp_score": score, "dpdpScore": score,
        }

    def connect_tenant(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Showcase only: a relabelled copy of the fictional sample tenant for the caller. It connects to nothing.

        The hosted preview is shared by every visitor, so nothing a visitor types is stored: shared state is
        left as it is (otherwise one visitor's account ID or role ARN would be shown to everyone else).
        """

        def clip(value: Any, limit: int) -> str:
            return str(value or "").strip()[:limit]

        with self._lock:
            tenant = copy.deepcopy(self.tenant)
            counts = self._workspace_counts()
        org_name = clip(data.get("orgName") or data.get("org_name"), 80) or "Sample organisation"
        reg = clip(data.get("region"), 32) or "ap-south-1"
        aws_acc = clip(data.get("awsAccountId") or data.get("aws_account_id"), 12)
        conn_time = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        tenant.update({
            "org_name": org_name,
            "orgName": org_name,
            "aws_account_id": aws_acc,
            "awsAccountId": aws_acc,
            "region": reg,
            "status": "ACTIVE",
            "sample": True,
            **counts,
            "connected_at": conn_time,
            "connectedAt": conn_time,
        })
        return tenant

    def recalculate(self):
        """Score every rule from what the latest scan reports.

        A finding the scan still reports is open, whatever its review state: approving it, exporting a
        patch or opening a pull request does not change the score. The score is the share of checked
        resources with no open finding for the rule (`checked_count` comes from the scan). Only a
        re-scan that no longer reports a finding (with coverage) raises it.
        """
        with self._lock:
            self._normalize_findings()
            by_id = {f.get("finding_id"): f for f in self.findings if isinstance(f, dict)}
            scores: List[int] = []
            for rule in self.compliance:
                if rule.get("is_visibility_flag"):
                    continue
                f_ids = rule.get("finding_ids", []) or []
                open_findings = [by_id[i] for i in f_ids if i in by_id and by_id[i].get("remediation_status") != "VERIFIED"]
                failing_resources = {_resource_key(f) for f in open_findings}
                rule["failing_count"] = len(open_findings)
                rule["violations_count"] = len(open_findings)
                rule["open_count"] = len(open_findings)
                rule["failing_resources"] = len(failing_resources)
                rule["not_rechecked_count"] = sum(1 for f in open_findings if f.get("coverage_state") == "not_rechecked")
                rule["approved_open_count"] = sum(
                    1 for f in open_findings if f.get("auto_apply_status") in ("APPROVED", "APPLIED")
                )
                rule["verified_count"] = sum(
                    1 for v in self.verified_findings if v.get("compliance_rule_id") == rule.get("rule_id")
                )
                checked = rule.get("checked_count")
                if isinstance(checked, int) and checked > 0:
                    checked = max(checked, len(failing_resources))
                    rule["score_pct"] = int(round(100 * (checked - len(failing_resources)) / checked))
                    rule["score_basis"] = f"{checked - len(failing_resources)} of {checked} checked resources pass"
                else:
                    rule["score_pct"] = 100 if not open_findings else 0
                    rule["score_basis"] = "no resources were checked for this rule" if not open_findings else "open findings"
                scores.append(rule["score_pct"])
                if not open_findings:
                    rule["status"] = "PASS"
                elif len(open_findings) == 1:
                    rule["status"] = "WARNING"
                else:
                    rule["status"] = "FAIL"
            if isinstance(getattr(self, "tenant", None), dict):
                overall = int(round(sum(scores) / len(scores))) if scores else None
                self.tenant["dpdp_score"] = overall
                self.tenant["dpdpScore"] = overall

    def approve_finding(self, finding_id: str, reviewed: Optional[str] = None) -> Optional[Dict[str, Any]]:
        with self._lock:
            target = None
            for f in self.findings:
                if f["finding_id"] == finding_id:
                    current = proposal_digest(f)
                    if f.get("coverage_state") == "not_rechecked" or (reviewed is not None and reviewed != current):
                        raise ValueError("Evidence or proposal changed. Refresh the finding before approval.")
                    if self.has_live_scan() and reviewed != current:
                        raise ValueError("Send the review_digest from the finding you reviewed.")
                    f["approved_proposal"] = current
                    # Approval records a human decision. ARGUS never deploys the change itself, so the
                    # finding stays open until a re-scan confirms the fix.
                    f["auto_apply_status"] = "APPROVED"
                    f["status"] = "APPROVED"
                    f["approved_at"] = _now_iso()
                    target = f
                    break
            if target:
                self.recalculate()
                self._persist()
        if target:
            self.audit_append("human_approved", {"trust_record_id": target.get("trust_record_id"),
                                                 "proposal_digest": target["approved_proposal"],
                                                 "route": target.get("route"), "gate_status": target.get("gate_status"),
                                                 "patch_sha": (target.get("change_plan") or {}).get("patch_sha")},
                              finding_id=finding_id, actor="reviewer")
            self._queue_resolve(finding_id, "approved", "reviewer", "approved in the dashboard")
        return target

    def get_overview(self, budget: int = 3) -> Dict[str, Any]:
        with self._lock:
            self.recalculate()
            pending = [
                f for f in self.findings
                if f.get("auto_apply_status") in ("NEEDS_APPROVAL", "ESCALATED")
            ]
            waiting = pending[:4]

            # Calculate dynamic headline
            num_words = ["Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten"]
            word = num_words[budget] if 0 <= budget < len(num_words) else str(budget)
            
            # Interdiction calculation for budget
            inter_data = _slice_interdiction_for_budget(self.interdiction, budget)

            total_reduction = inter_data["baseline_likelihood"] - inter_data["residual_likelihood"]
            n_selected = len(inter_data.get("selected_fixes") or inter_data.get("selected_findings") or [])
            if 0 < n_selected < budget:
                word = num_words[n_selected]
            headline = f"{word} fixes remove most of your exposure." if budget > 1 and n_selected != 1 else "One fix removes most of your exposure."

            base_pct = round(inter_data["baseline_likelihood"] * 100)
            res_pct = round(inter_data["residual_likelihood"] * 100)
            subline = f"Modelled attack likelihood drops from {base_pct}% to {res_pct}%."
            if self.findings and total_reduction <= 1e-6:
                managed = (self.interdiction or {}).get("non_actionable") or []
                if base_pct <= 0:
                    headline = "No modelled attack path reaches a crown jewel."
                    subline = "Modelled attack likelihood is 0%. Findings below are still worth fixing."
                else:
                    headline = "No fix in the plan lowers this exposure yet."
                    if managed:
                        m = managed[0]
                        subline = (
                            f"Modelled attack likelihood stays at {base_pct}%: a path runs through the AWS-managed "
                            f"{m.get('policy')} policy on {', '.join(m.get('principals') or [])}. Detach it by hand."
                        )
                    else:
                        subline = f"Modelled attack likelihood stays at {base_pct}% at this budget."

            m2_certified = False
            if LOCAL_ENGINE_AVAILABLE and get_m2_status is not None:
                try:
                    m2_certified = bool(get_m2_status().get("certified", False))
                except Exception:
                    m2_certified = False

            if not self.has_live_scan() and get_runtime_mode() == "local_agent":
                headline = "No scan yet."
                subline = "Scan a Terraform folder, a Git repository, a plan file or an AWS account to see your attack paths and fixes."
            region = self.tenant.get("region")
            return {
                "scan_id": self.scan_id,
                "region": (f"{region} (Mumbai, India)" if region == "ap-south-1" else region),
                "scanned_time": self.scanned_time,
                "is_on_device": True,
                "runtime_mode": get_runtime_mode(),
                "source_mode": getattr(self, "source_mode", "demo_seed"),
                "user_name": self.tenant.get("org_name") or "Your workspace",
                "certified": m2_certified,
                "headline": headline,
                "subline": subline,
                "action_button_label": "Review interdiction plan",
                "auto_apply_threshold_pct": 95,
                "waiting_findings": waiting,
                "compliance": copy.deepcopy(self.compliance),
                "interdiction": inter_data,
                "pending_approvals_count": len(pending),
                "graph_summary": {
                    "total_nodes": len(self.graph["nodes"]),
                    "total_edges": len(self.graph["edges"])
                },
                "data_source": self.data_source(),
                "last_scan": self.last_scan_info(),
                "verified_count": len(self.verified_findings),
                "warnings": list(self.scan_warnings),
                "coverage_summary": _coverage_summary(self.coverage) if _coverage_summary else None,
            }


# Global state singleton
STATE = StateManager()

# -----------------------------------------------------------------------------
# SCAN JOBS (local_agent): background scans with real progress, history and re-scan
# -----------------------------------------------------------------------------

SCAN_KINDS = ("terraform", "tfplan", "github", "aws")
_SCAN_COUNT_KEYS = ("accounts", "regions", "resources", "nodes", "edges", "findings")
# Scanner callbacks fill 0..40 % of the bar, the analysis pipeline 40..100 %.
_SCANNER_SHARE = 0.4


class ScanUnavailableError(RuntimeError):
    """The scanner needed for this source is not part of this build."""


def _new_scan_id() -> str:
    return f"scan-local-{int(time.time())}-{secrets.token_hex(3)}"


def _clamp01(value: Any) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if v != v else max(0.0, min(1.0, v))


def _dedupe(items: List[Any]) -> List[Any]:
    out: List[Any] = []
    for it in items:
        if it and it not in out:
            out.append(it)
    return out


def _call_with_supported_kwargs(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Tuple[Any, List[str]]:
    """Call fn with only the keyword arguments its signature accepts.

    Lets the API pass newer options (marks, on_progress, regions, targets) to engine
    functions while still working with builds that predate them. Returns the result and
    the names of the arguments that were dropped.
    """
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return fn(*args, **kwargs), []
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return fn(*args, **kwargs), []
    accepted = {k: v for k, v in kwargs.items() if k in params}
    dropped = [k for k in kwargs if k not in params]
    return fn(*args, **accepted), dropped


class ScanJobRegistry:
    """Thread-safe registry of scan jobs. At most one scan runs at a time."""

    def __init__(self, max_jobs: int = 50):
        self._lock = threading.Lock()
        self._jobs: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        self._threads: Dict[str, threading.Thread] = {}
        self._active: Optional[str] = None
        self._max_jobs = max_jobs

    def begin(
        self,
        source_type: str,
        target: str,
        *,
        rescan_of: Optional[str] = None,
        scan_id: Optional[str] = None,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Reserve the scan slot. Returns (job, None) or (None, active_scan_id)."""
        with self._lock:
            if self._active is not None and self._jobs.get(self._active, {}).get("state") == "running":
                return None, self._active
            sid = scan_id or _new_scan_id()
            job = {
                "scan_id": sid,
                "state": "running",
                "stage": "queued",
                "progress": 0.0,
                "counts": {k: 0 for k in _SCAN_COUNT_KEYS},
                "warnings": [],
                "error": None,
                "error_code": None,
                "forbidden_permissions": [],
                "started_at": _now_iso(),
                "finished_at": None,
                "source_type": source_type,
                "target": target,
                "rescan_of": rescan_of,
                "result": None,
            }
            self._jobs[sid] = job
            self._active = sid
            while len(self._jobs) > self._max_jobs:
                oldest = next(iter(self._jobs))
                if oldest == sid:
                    break
                self._jobs.pop(oldest, None)
                self._threads.pop(oldest, None)
            return copy.deepcopy(job), None

    def attach_thread(self, scan_id: str, thread: threading.Thread) -> None:
        with self._lock:
            self._threads[scan_id] = thread

    def progress(
        self,
        scan_id: str,
        stage: Optional[str],
        progress: Optional[float] = None,
        counts: Optional[Dict[str, Any]] = None,
        warnings: Optional[List[str]] = None,
    ) -> None:
        with self._lock:
            job = self._jobs.get(scan_id)
            if job is None or job["state"] != "running":
                return
            if stage:
                job["stage"] = str(stage)
            if progress is not None:
                job["progress"] = round(max(job["progress"], _clamp01(progress)), 4)
            for k, v in (counts or {}).items():
                if k in job["counts"]:
                    try:
                        job["counts"][k] = int(v)
                    except (TypeError, ValueError):
                        pass
            if warnings:
                job["warnings"] = _dedupe(job["warnings"] + [str(w) for w in warnings])

    def finish(self, scan_id: str, *, state: str, **fields: Any) -> None:
        with self._lock:
            job = self._jobs.get(scan_id)
            if job is not None:
                job["state"] = state
                job["finished_at"] = _now_iso()
                if state == "done":
                    job["stage"] = "done"
                    job["progress"] = 1.0
                for k, v in fields.items():
                    if k == "counts" and isinstance(v, dict):
                        job["counts"].update({ck: cv for ck, cv in v.items() if ck in job["counts"]})
                    elif k == "warnings" and v:
                        job["warnings"] = _dedupe(job["warnings"] + [str(w) for w in v])
                    else:
                        job[k] = v
            if self._active == scan_id:
                self._active = None

    def get(self, scan_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(scan_id)
            return copy.deepcopy(job) if job else None

    def active_ids(self) -> List[str]:
        with self._lock:
            return [sid for sid, j in self._jobs.items() if j.get("state") == "running"]

    def wait(self, scan_id: str, timeout: float = 60.0) -> Optional[Dict[str, Any]]:
        """Block until the job's worker thread exits (tests / CLI)."""
        with self._lock:
            thread = self._threads.get(scan_id)
        if thread is not None:
            thread.join(timeout)
        return self.get(scan_id)

    def clear(self) -> None:
        with self._lock:
            self._jobs.clear()
            self._threads.clear()
            self._active = None


SCAN_JOBS = ScanJobRegistry()


def _loopback_endpoint(raw: Any) -> str:
    """Ollama endpoints must be on this machine: the agent does not send requests elsewhere for a web page."""
    endpoint = str(raw or "http://127.0.0.1:11434").strip()
    parsed = urlparse(endpoint)
    if parsed.scheme not in ("http", "https") or (parsed.hostname or "").lower() not in _LOOPBACK_HOSTNAMES:
        raise ValueError("The Ollama endpoint must be on this machine, e.g. http://127.0.0.1:11434")
    return endpoint


def _as_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _normalize_scan_params(kind: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Validate a scan request body and return the parameters stored for re-scan."""
    region = str(payload.get("region") or "ap-south-1").strip() or "ap-south-1"
    org = payload.get("orgName") or payload.get("org_name") or None
    if kind == "terraform":
        directory = str(payload.get("directory") or "").strip()
        if not directory:
            raise ValueError("Missing required field: directory")
        return {"directory": directory, "region": region, "orgName": org}
    if kind == "tfplan":
        plan_path = str(payload.get("planPath") or payload.get("plan_path") or "").strip()
        plan_json = payload.get("planJson", payload.get("plan_json"))
        if plan_json is not None and not isinstance(plan_json, dict):
            raise ValueError("planJson must be the JSON object printed by `terraform show -json`")
        if not plan_path and plan_json is None:
            raise ValueError("Missing required field: planPath or planJson")
        config_dir = str(payload.get("configDir") or payload.get("config_dir") or "").strip() or None
        return {"planPath": plan_path or None, "planJson": plan_json, "configDir": config_dir, "region": region, "orgName": org}
    if kind == "github":
        repo_url = str(payload.get("repoUrl") or payload.get("repo_url") or "").strip()
        if not repo_url:
            raise ValueError("Missing required field: repoUrl")
        # Only remote repositories over the API: file:// and loopback http:// would let a
        # request read arbitrary local git directories.
        url_scheme = (urlparse(repo_url).scheme or "").lower()
        if url_scheme in ("file", "http"):
            raise ValueError(
                "Only https://, ssh:// or git@ repository URLs are accepted. Scan local folders with the Terraform folder option."
            )
        return {
            "repoUrl": repo_url,
            "branch": (str(payload.get("branch") or "").strip() or None),
            "subpath": (str(payload.get("subpath") or "").strip() or None),
            "region": region,
            "orgName": org,
        }
    if kind == "aws":
        regions_raw = payload.get("regions") or []
        if isinstance(regions_raw, str):
            regions_raw = [r for r in regions_raw.split(",")]
        if not isinstance(regions_raw, list):
            raise ValueError("regions must be a list of AWS region names")
        regions = _dedupe([str(r).strip() for r in regions_raw if str(r).strip()])
        targets_raw = payload.get("targets") or []
        if not isinstance(targets_raw, list):
            raise ValueError("targets must be a list of {profile?, roleArn?, externalId?, label?}")
        targets: List[Dict[str, Any]] = []
        for t in targets_raw:
            if not isinstance(t, dict):
                raise ValueError("Each target must be an object {profile?, roleArn?, externalId?, label?}")
            tgt = {
                "profile": (str(t.get("profile") or "").strip() or None),
                "role_arn": (str(t.get("roleArn") or t.get("role_arn") or "").strip() or None),
                "external_id": (str(t.get("externalId") or t.get("external_id") or "").strip() or None),
                "label": (str(t.get("label") or "").strip() or None),
            }
            if not tgt["profile"] and not tgt["role_arn"]:
                raise ValueError("Each target needs a profile or a roleArn")
            targets.append({k: v for k, v in tgt.items() if v is not None})
        return {
            "profile": payload.get("profile") or None,
            "roleArn": payload.get("roleArn") or payload.get("role_arn") or None,
            "externalId": payload.get("externalId") or payload.get("external_id") or None,
            "region": regions[0] if regions and not payload.get("region") else region,
            "regions": regions,
            "targets": targets,
            "assetAdvisories": payload.get("assetAdvisories") is True,
            "orgName": org,
        }
    raise ValueError(f"Unknown scan source: {kind}")


def _scan_target_label(kind: str, params: Dict[str, Any]) -> str:
    if kind == "terraform":
        return str(params.get("directory") or "")
    if kind == "tfplan":
        return str(params.get("planPath") or "plan.json (uploaded)")
    if kind == "github":
        return str(params.get("repoUrl") or "")
    if kind == "aws":
        labels = [params.get("roleArn") or params.get("profile") or "default credentials"]
        labels += [t.get("label") or t.get("role_arn") or t.get("profile") for t in params.get("targets") or []]
        return ", ".join(str(x) for x in labels if x)
    return ""


def _scan_key(kind: str, params: Dict[str, Any]) -> str:
    """Identity of a scan source: the same key means a later scan is a re-scan of it."""
    if kind == "terraform":
        try:
            ident: Any = str(Path(params.get("directory") or "").expanduser().resolve()).lower()
        except Exception:
            ident = str(params.get("directory") or "")
    elif kind == "tfplan":
        ident = params.get("planPath") or "inline"
    elif kind == "github":
        ident = [params.get("repoUrl"), params.get("branch"), params.get("subpath")]
    else:
        ident = [
            params.get("profile"),
            params.get("roleArn"),
            sorted(params.get("regions") or [params.get("region")]),
            sorted((t.get("role_arn") or t.get("profile") or "") for t in params.get("targets") or []),
        ]
    return f"{kind}:{json.dumps(ident, sort_keys=True, default=str)}"


def _scanner_unavailable_message(kind: str) -> Optional[str]:
    if not LOCAL_ENGINE_AVAILABLE or run_local_scan_pipeline is None:
        return {
            "terraform": "Local Terraform scanner unavailable",
            "tfplan": "Local Terraform plan scanner unavailable",
            "github": "Local GitHub scanner unavailable",
            "aws": "Local AWS scanner unavailable",
        }.get(kind, "Local scanner unavailable")
    if kind == "terraform" and scan_terraform_directory is None:
        return "Local Terraform scanner unavailable"
    if kind == "tfplan" and scan_terraform_plan is None:
        return "Local Terraform plan scanner unavailable"
    if kind == "github" and (clone_terraform_repo is None or scan_terraform_directory is None):
        return "Local GitHub scanner unavailable"
    if kind == "aws" and scan_aws_account is None:
        return "Local AWS scanner unavailable"
    return None


def _marks_for_pipeline() -> Dict[str, Dict[str, Optional[bool]]]:
    return {
        node_id: {"crown_jewel": m.get("crown_jewel"), "entry": m.get("entry")}
        for node_id, m in STATE.get_marks().items()
        if m.get("crown_jewel") is not None or m.get("entry") is not None
    }


def _fallback_inventory(scan_res: Dict[str, Any], pipeline_res: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Inventory rows when the pipeline does not return them (older engine builds)."""
    nodes = {n.get("id"): n for n in (pipeline_res.get("graph") or {}).get("nodes", []) if isinstance(n, dict)}
    findings = pipeline_res.get("findings") or []
    rows: List[Dict[str, Any]] = []
    resources = scan_res.get("resources") or []
    if resources:
        for r in resources:
            if not isinstance(r, dict):
                continue
            rid = r.get("resource_id")
            node = nodes.get(rid) or {}
            count = sum(
                1
                for f in findings
                if rid and (f.get("resource_address") == rid or f.get("resource_name") == r.get("name"))
            )
            rows.append(
                dict(
                    r,
                    kind=node.get("kind"),
                    node_id=rid if node else None,
                    is_entry=bool(node.get("isEntry")),
                    is_crown_jewel=bool(node.get("isCrownJewel")),
                    findings_count=count,
                    risk=node.get("risk"),
                )
            )
        return rows
    source = "live" if scan_res.get("source_type") == "aws" else "iac"
    for nid, node in nodes.items():
        details = node.get("details") or {}
        rows.append(
            {
                "resource_id": nid,
                "name": node.get("label") or nid,
                "type": node.get("kind") or "unknown",
                "account_id": details.get("account_id") or scan_res.get("account_id"),
                "region": details.get("region"),
                "source": details.get("source") or source,
                "tags": details.get("tags") or {},
                "data_class": details.get("data_class"),
                "source_file": None,
                "address": None,
                "kind": node.get("kind"),
                "node_id": nid,
                "is_entry": bool(node.get("isEntry")),
                "is_crown_jewel": bool(node.get("isCrownJewel")),
                "findings_count": 0,
                "risk": node.get("risk"),
            }
        )
    return rows


def _execute_scan(
    kind: str,
    params: Dict[str, Any],
    *,
    scan_id: str,
    progress: Optional[Callable[..., None]] = None,
    rescan: bool = False,
    rescan_of: Optional[str] = None,
) -> Dict[str, Any]:
    """Run scanner + analysis pipeline, apply the result to STATE and return the summary.

    Raises on failure (callers map exceptions to HTTP errors or to a failed job).
    """
    scan_started = now_utc()
    unavailable = _scanner_unavailable_message(kind)
    if unavailable:
        raise ScanUnavailableError(unavailable)

    def emit(stage: str, value: float, counts: Optional[Dict[str, Any]] = None) -> None:
        if progress is None:
            return
        try:
            progress(stage, value, counts)
        except Exception:
            pass

    def scanner_cb(stage: str, value: float = 0.0, counts: Optional[Dict[str, Any]] = None, *_: Any) -> None:
        emit(stage, _SCANNER_SHARE * _clamp01(value), counts)

    def pipeline_cb(stage: str, value: float = 0.0, counts: Optional[Dict[str, Any]] = None, *_: Any) -> None:
        overall = 1.0 if stage == "done" else _SCANNER_SHARE + (1.0 - _SCANNER_SHARE) * _clamp01(value)
        # "done" from the pipeline means analysis finished; the job is done once STATE is updated.
        emit("gate" if stage == "done" else stage, min(overall, 0.99), counts)

    region = params.get("region") or "ap-south-1"
    github_org: Optional[str] = None
    extra_warnings: List[str] = []
    extra_summary: Dict[str, Any] = {}

    if kind == "terraform":
        emit("parse", 0.05)
        scan_res = scan_terraform_directory(params["directory"], approved_regions=[region])
        try:
            from local_engine.remediation import find_git_root as _find_git_root

            g_root = _find_git_root(Path(params["directory"]))
            if g_root and _inspect_repo_revision is not None:
                insp = _inspect_repo_revision(g_root)
                extra_summary = {
                    "repo_root": insp["repo_root"],
                    "repo_url": insp.get("remote_url"),
                    "branch": insp.get("branch"),
                    "commit": insp["head_sha"][:7],
                    "commit_full": insp["head_sha"],
                }
        except Exception:
            pass
    elif kind == "tfplan":
        emit("parse", 0.05)
        plan_input: Any = params.get("planJson") if params.get("planJson") is not None else params.get("planPath")
        plan_kwargs: Dict[str, Any] = {"approved_regions": [region]}
        if params.get("configDir"):
            plan_kwargs["config_dir"] = params["configDir"]
        scan_res, _ = _call_with_supported_kwargs(scan_terraform_plan, plan_input, **plan_kwargs)
    elif kind == "github":
        emit("clone", 0.02)
        cloned = clone_terraform_repo(params["repoUrl"], branch=params.get("branch"), subpath=params.get("subpath"))
        emit("parse", 0.15)
        scan_res = scan_terraform_directory(cloned["scan_dir"], approved_regions=[region])
        github_org = f"GitHub ({Path(str(cloned.get('clone_dir') or params['repoUrl'])).name.rsplit('-', 1)[0]})"
        extra_summary = {
            "repo_root": cloned.get("clone_dir"),
            "repo_url": cloned.get("repo_url", params["repoUrl"]),
            "branch": cloned.get("branch"),
            "subpath": cloned.get("subpath"),
            "commit": cloned.get("commit"),
            "commit_full": cloned.get("commit_full") or cloned.get("commit"),
        }
    elif kind == "aws":
        emit("auth_check", 0.01)
        targets = [dict(t) for t in params.get("targets") or []]
        kwargs: Dict[str, Any] = {
            "profile": params.get("profile"),
            "role_arn": params.get("roleArn"),
            "external_id": params.get("externalId"),
            "region": region,
            "regions": params.get("regions") or None,
            "targets": None,
            "asset_advisories": params.get("assetAdvisories") is True,
            "on_progress": scanner_cb,
        }
        if targets:
            primary = {}
            if kwargs["profile"] or kwargs["role_arn"]:
                primary = {"profile": kwargs["profile"], "role_arn": kwargs["role_arn"], "external_id": kwargs["external_id"], "label": "primary"}
                primary = {k: v for k, v in primary.items() if v}
            kwargs["targets"] = ([primary] if primary else []) + targets
        try:
            scan_res, dropped = _call_with_supported_kwargs(scan_aws_account, **kwargs)
        except IamGuardBlockedError as exc:
            STATE.record_iam_guard(
                {
                    "blocked": True,
                    "identity": getattr(exc, "identity", ""),
                    "forbidden": list(getattr(exc, "forbidden", []) or []),
                    "watchlist": [],
                    "scan_id": scan_id,
                }
            )
            raise
        if "targets" in dropped and targets:
            extra_warnings.append(
                "This engine build scans one AWS identity per scan; extra targets were ignored."
            )
            if not (kwargs["profile"] or kwargs["role_arn"]):
                first = targets[0]
                scan_res, _ = _call_with_supported_kwargs(
                    scan_aws_account,
                    profile=first.get("profile"),
                    role_arn=first.get("role_arn"),
                    external_id=first.get("external_id"),
                    region=region,
                )
        if "regions" in dropped and len(params.get("regions") or []) > 1:
            extra_warnings.append(f"This engine build scans one region per scan; only {region} was scanned.")
        watch = list(scan_res.get("watchlist_warnings") or [])
        STATE.record_iam_guard(
            {
                "blocked": False,
                "identity": scan_res.get("identity"),
                "forbidden": [],
                "watchlist": watch,
                "account_ids": scan_res.get("account_ids") or [scan_res.get("account_id")],
                "scan_id": scan_id,
            }
        )
        extra_warnings += [f"{w} granted (watchlist)" if ":" in str(w) and " " not in str(w) else str(w) for w in watch]
        extra_summary = {
            "account_id": scan_res.get("account_id"),
            "identity": scan_res.get("identity"),
            "watchlist_warnings": watch,
        }
    else:
        raise ValueError(f"Unknown scan source: {kind}")

    resources_n = len(scan_res.get("resources") or [])
    scan_accounts = scan_res.get("account_ids") or ([scan_res["account_id"]] if scan_res.get("account_id") else [])
    scan_regions = scan_res.get("regions") or ([region] if kind == "aws" else [])
    emit(
        "graph",
        _SCANNER_SHARE,
        {
            "resources": resources_n,
            "accounts": len(scan_accounts),
            "regions": len(scan_regions),
            "findings": len(scan_res.get("raw_findings") or []),
        },
    )

    remediation_ctx: Dict[str, Any] = {}
    pipeline_res, _ = _call_with_supported_kwargs(
        run_local_scan_pipeline,
        scan_res,
        region=region,
        marks=_marks_for_pipeline(),
        on_progress=pipeline_cb,
        context_out=remediation_ctx,
    )
    pipeline_res = dict(pipeline_res)
    pipeline_res["scan_id"] = scan_id
    if not pipeline_res.get("inventory"):
        pipeline_res["inventory"] = _fallback_inventory(scan_res, pipeline_res)
    pipeline_res["warnings"] = _dedupe(
        [str(w) for w in (pipeline_res.get("warnings") or [])]
        + [str(w) for w in (scan_res.get("scan_warnings") or [])]
        + extra_warnings
    )
    pipeline_res["account_ids"] = list(pipeline_res.get("account_ids") or scan_accounts)
    pipeline_res["regions"] = list(pipeline_res.get("regions") or scan_regions or [region])
    if extra_summary.get("repo_root") or extra_summary.get("repo_url"):
        pipeline_res["repo_meta"] = {
            k: extra_summary.get(k)
            for k in ("repo_root", "repo_url", "branch", "subpath", "commit", "commit_full")
            if extra_summary.get(k) is not None
        }
    if kind == "github":
        pipeline_res.setdefault("target", scan_res.get("target", ""))

    if kind == "aws":
        default_org = f"AWS {scan_res.get('account_id')}"
    elif kind == "github":
        default_org = github_org
    else:
        default_org = None

    key = _scan_key(kind, params)
    # Decisions and verifications carry over only when the scan reads the same source again. A request
    # flagged as a re-scan that points somewhere else is treated as a new scan.
    carry = STATE.has_live_scan() and STATE.scan_key == key
    if rescan and not carry:
        pipeline_res["warnings"].append(
            "This re-scan read a different source than the previous scan, so earlier decisions were not carried "
            "over and no fix was marked as verified."
        )
    stats = STATE.apply_scan_payload(
        pipeline_res,
        org_name=params.get("orgName") or default_org,
        region=region,
        carry_over=carry,
        scan_key=key,
        rescan_of=rescan_of,
    )
    if kind == "aws" and isinstance(STATE.store, LocalStateStore):
        assets = [dict(r, scope_scan=scan_id) for r in pipeline_res["inventory"]]
        AdvisoryStore(STATE.store.db_path).reconcile(digest(key), assets, scan_id, scan_started)
    STATE.save_scan_params(kind, params)
    try:
        STATE.record_remediation(pipeline_res, remediation_ctx)
    except Exception as exc:  # the scan result stands; the console says the audit write failed
        pipeline_res["warnings"].append(f"Audit log / approval queue update failed ({type(exc).__name__})")

    findings_n = len(pipeline_res.get("findings") or [])
    nodes_n = len((pipeline_res.get("graph") or {}).get("nodes", []))
    edges_n = len((pipeline_res.get("graph") or {}).get("edges", []))
    summary: Dict[str, Any] = {
        "success": True,
        "scan_id": scan_id,
        "source_type": "terraform" if kind == "github" else pipeline_res.get("source_type", kind),
        "target": scan_res.get("target", ""),
        "files_scanned": scan_res.get("files_scanned", []),
        "opa_used": bool(scan_res.get("opa_used", False)),
        "findings_count": findings_n,
        "nodes_count": nodes_n,
        "edges_count": edges_n,
        "resources_count": len(pipeline_res.get("inventory") or []),
        "m2_status": pipeline_res.get("m2_status"),
        "warnings": pipeline_res["warnings"],
        "account_ids": pipeline_res["account_ids"],
        "regions": pipeline_res["regions"],
        "crown_jewel_source": pipeline_res.get("crown_jewel_source"),
        "rescan": bool(carry),
        "rescan_of": rescan_of,
        "carried_over": stats.get("carried_over", 0),
        "newly_verified": stats.get("newly_verified", 0),
        "not_rechecked": stats.get("not_rechecked", 0),
        "verified_count": stats.get("verified_count", 0),
        "coverage_summary": _coverage_summary(pipeline_res.get("coverage")) if _coverage_summary else None,
    }
    summary.update(extra_summary)
    return summary


def _summary_counts(summary: Dict[str, Any]) -> Dict[str, int]:
    return {
        "accounts": len(summary.get("account_ids") or []),
        "regions": len(summary.get("regions") or []),
        "resources": int(summary.get("resources_count") or 0),
        "nodes": int(summary.get("nodes_count") or 0),
        "edges": int(summary.get("edges_count") or 0),
        "findings": int(summary.get("findings_count") or 0),
    }


def _error_code_for(exc: BaseException) -> str:
    if isinstance(exc, IamGuardBlockedError) and hasattr(exc, "forbidden"):
        return "IAM_GUARD_BLOCKED"
    if isinstance(exc, ScanUnavailableError):
        return "SCANNER_UNAVAILABLE"
    if isinstance(exc, (FileNotFoundError, ValueError)):
        return "INVALID_INPUT"
    return "SCAN_FAILED"


def _run_scan_job(
    scan_id: str,
    kind: str,
    params: Dict[str, Any],
    *,
    rescan: bool = False,
    rescan_of: Optional[str] = None,
    reraise: bool = False,
) -> Optional[Dict[str, Any]]:
    """Execute one reserved scan job; always leaves it done or failed (never stuck running)."""

    def on_progress(stage: str, value: float, counts: Optional[Dict[str, Any]] = None) -> None:
        SCAN_JOBS.progress(scan_id, stage, value, counts)

    try:
        summary = _execute_scan(kind, params, scan_id=scan_id, progress=on_progress, rescan=rescan, rescan_of=rescan_of)
    except BaseException as exc:  # noqa: BLE001 - every failure must end the job
        code = _error_code_for(exc)
        message = str(exc) or exc.__class__.__name__
        SCAN_JOBS.finish(
            scan_id,
            state="failed",
            error=message,
            error_code=code,
            forbidden_permissions=list(getattr(exc, "forbidden", []) or []) if code == "IAM_GUARD_BLOCKED" else [],
        )
        store = getattr(STATE, "store", None)
        if store is not None:
            try:
                job = SCAN_JOBS.get(scan_id) or {}
                store.record_scan(
                    scan_id,
                    "terraform" if kind == "github" else kind,
                    _scan_target_label(kind, params),
                    0,
                    0,
                    0,
                    state="failed",
                    error=message,
                    scanned_at=job.get("started_at"),
                    rescan_of=rescan_of,
                )
            except Exception:
                pass
        if reraise or not isinstance(exc, Exception):
            raise
        return None
    SCAN_JOBS.finish(scan_id, state="done", result=summary, warnings=summary.get("warnings"), counts=_summary_counts(summary))
    return summary


def start_scan_job(
    kind: str,
    params: Dict[str, Any],
    *,
    rescan: bool = False,
    rescan_of: Optional[str] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Start a background scan. Returns (job, None) or (None, active_scan_id) when busy."""
    job, active = SCAN_JOBS.begin(kind if kind != "github" else "terraform", _scan_target_label(kind, params), rescan_of=rescan_of)
    if job is None:
        return None, active
    thread = threading.Thread(
        target=_run_scan_job,
        args=(job["scan_id"], kind, params),
        kwargs={"rescan": rescan, "rescan_of": rescan_of},
        name=f"argus-scan-{job['scan_id']}",
        daemon=True,
    )
    SCAN_JOBS.attach_thread(job["scan_id"], thread)
    thread.start()
    return job, None


def get_scan_status_payload(scan_id: str) -> Optional[Dict[str, Any]]:
    job = SCAN_JOBS.get(scan_id)
    if job is not None:
        return job
    # Finished before this process started: answer from the persisted history.
    store = getattr(STATE, "store", None)
    row = None
    if store is not None and hasattr(store, "get_scan"):
        try:
            row = store.get_scan(scan_id)
        except Exception:
            row = None
    if not row:
        return None
    state = row.get("state") or "done"
    return {
        "scan_id": scan_id,
        "state": state,
        "stage": "done" if state == "done" else "queued",
        "progress": 1.0 if state == "done" else 0.0,
        "counts": {
            "accounts": len(row.get("account_ids") or []),
            "regions": len(row.get("regions") or []),
            "resources": row.get("resources_count") or 0,
            "nodes": row.get("nodes_count") or 0,
            "edges": row.get("edges_count") or 0,
            "findings": row.get("findings_count") or 0,
        },
        "warnings": [],
        "error": row.get("error"),
        "error_code": None,
        "forbidden_permissions": [],
        "started_at": row.get("scanned_at"),
        "finished_at": row.get("finished_at"),
        "source_type": row.get("source_type"),
        "target": row.get("target"),
        "rescan_of": row.get("rescan_of"),
        "result": None,
    }


def get_scans_payload(limit: int = 50) -> Dict[str, Any]:
    store = getattr(STATE, "store", None)
    rows: List[Dict[str, Any]] = []
    if store is not None:
        try:
            rows = store.list_scans(limit=limit)
        except Exception:
            rows = []
    return {"scans": rows, "active": SCAN_JOBS.active_ids()}


# -----------------------------------------------------------------------------
# INVENTORY, DOCTOR AND SCANNER ROLE PAYLOADS (local_agent)
# -----------------------------------------------------------------------------

def get_inventory_payload() -> Dict[str, Any]:
    with STATE._lock:
        has_scan = STATE.has_live_scan()
        rows = copy.deepcopy(STATE.inventory) if has_scan else []
        warnings = list(STATE.scan_warnings) if has_scan else []
    summary: Dict[str, Dict[str, int]] = {"by_type": {}, "by_account": {}, "by_region": {}, "by_source": {}}
    for r in rows:
        for bucket, field in (("by_type", "type"), ("by_account", "account_id"), ("by_region", "region"), ("by_source", "source")):
            k = str(r.get(field) or "unknown")
            summary[bucket][k] = summary[bucket].get(k, 0) + 1
    with STATE._lock:
        coverage = copy.deepcopy(STATE.coverage) if has_scan else None
    return {
        "rows": rows,
        "summary": summary,
        "last_scan": STATE.last_scan_info(),
        "warnings": warnings,
        "coverage": coverage,
        "coverage_summary": _coverage_summary(coverage) if _coverage_summary else None,
    }


_DOCTOR_MIN_FREE_GB_ERROR = 1.0
_DOCTOR_MIN_FREE_GB_WARN = 5.0


def _time_ago(iso_ts: Optional[str]) -> str:
    if not iso_ts:
        return "unknown time"
    try:
        then = calendar.timegm(time.strptime(iso_ts[:19], "%Y-%m-%dT%H:%M:%S"))
        delta = max(0, int(time.time() - then))
    except Exception:
        return iso_ts
    if delta < 90:
        return "just now"
    if delta < 3600:
        return f"{delta // 60} min ago"
    if delta < 86400:
        return f"{delta // 3600} h ago"
    return f"{delta // 86400} d ago"


def get_doctor_payload() -> Dict[str, Any]:
    """Setup checklist (plan §10.2). Every check reflects the real local state."""
    checks: List[Dict[str, Any]] = []

    def add(cid: str, label: str, state: str, detail: str, action: Optional[Dict[str, Any]] = None) -> None:
        checks.append({"id": cid, "label": label, "state": state, "detail": detail, "action": action})

    # 1. Engine + session token (reaching this endpoint requires a valid token)
    add(
        "engine",
        "Local engine",
        "ok" if LOCAL_ENGINE_AVAILABLE else "error",
        (
            f"ARGUS local engine is running in {get_runtime_mode()} mode; this dashboard holds a valid session token."
            if LOCAL_ENGINE_AVAILABLE
            else "The local engine modules failed to load; scans are unavailable in this build."
        ),
    )

    # 2. OPA verification gate
    opa_path = None
    if find_opa_binary is not None:
        try:
            opa_path = find_opa_binary()
        except Exception:
            opa_path = None
    if opa_path:
        add("opa", "OPA verification gate", "ok", f"OPA found at {opa_path}. Every fix is checked against the Rego policies.")
    else:
        add(
            "opa",
            "OPA verification gate",
            "error",
            "OPA was not found (OPA_BIN, bundled bin/, PATH). Scans still run, but the verification gate is skipped and every fix is marked SKIPPED_NO_OPA.",
            {"kind": "open_url", "label": "Get OPA", "value": "https://www.openpolicyagent.org/docs/latest/#running-opa"},
        )

    # 3. Ollama + ARGUS model
    ollama: Dict[str, Any] = {}
    if check_ollama_status is not None:
        try:
            ollama = check_ollama_status() or {}
        except Exception as exc:
            ollama = {"running": False, "error": str(exc)}
    model_ready = bool(ollama.get("argus_sft_ready") or ollama.get("argus_rft_ready"))
    if ollama.get("running") and model_ready:
        add("ollama", "Local model (Ollama)", "ok", f"Ollama {ollama.get('version') or ''} is running with an ARGUS model.".replace("  ", " "))
    elif ollama.get("running") and ollama.get("base_model_ready"):
        add(
            "ollama",
            "Local model (Ollama)",
            "ok",
            f"Ollama {ollama.get('version') or ''} is running with the base model {ollama.get('base_model')} "
            "(not fine-tuned). Tier 1 drafts fixes with it; every draft must pass the OPA gate and a human approval.".replace("  ", " "),
        )
    elif ollama.get("running"):
        add(
            "ollama",
            "Local model (Ollama)",
            "warn",
            "Ollama is running but no ARGUS model (argus-m1-sft / argus-m1-rft) is installed. Template fixes (T0) still work; other findings escalate to a human.",
            {"kind": "setup_model", "label": "Set up model"},
        )
    elif ollama.get("ollama_installed"):
        add(
            "ollama",
            "Local model (Ollama)",
            "warn",
            "Ollama is installed but not running. Template fixes (T0) still work; model fixes (T1) need Ollama.",
            {"kind": "start_ollama", "label": "Start Ollama"},
        )
    else:
        add(
            "ollama",
            "Local model (Ollama)",
            "warn",
            "Ollama is not installed. Template fixes (T0) still work; install Ollama for model fixes (T1).",
            {"kind": "open_url", "label": "Download Ollama", "value": "https://ollama.com/download"},
        )

    # 4. M2 autonomy calibration
    m2: Dict[str, Any] = {}
    if get_m2_status is not None:
        try:
            m2 = get_m2_status() or {}
        except Exception:
            m2 = {}
    if m2.get("certified"):
        add("m2", "Autonomy calibration (M2)", "ok", m2.get("message") or "M2 conformal calibration certified.")
    else:
        add(
            "m2",
            "Autonomy calibration (M2)",
            "info",
            (m2.get("message") or "Autonomy OFF: awaiting M2 calibration.") + " Every fix waits for human approval.",
        )

    # 5. Source connected (last scan)
    last = STATE.last_scan_info()
    if last is None and getattr(STATE, "store", None) is not None:
        try:
            done = STATE.store.list_scans(limit=1, state="done")
            if done:
                row = done[0]
                last = {"scan_id": row["scan_id"], "scanned_at": row["scanned_at"], "source_type": row["source_type"], "target": row["target"]}
        except Exception:
            last = None
    if last:
        add(
            "source",
            "Source connected",
            "ok",
            f"Last scan: {last.get('source_type')} · {last.get('target') or 'workspace'} · {_time_ago(last.get('scanned_at'))}.",
            {"kind": "scan", "label": "Re-scan"},
        )
    else:
        add(
            "source",
            "Source connected",
            "warn",
            "No scan yet. Scan Terraform, a plan file, a repository or an AWS account; pages stay empty until then.",
            {"kind": "scan", "label": "Run a scan"},
        )

    # 6. AWS identity safety (iam_guard result of the last live scan)
    guard = getattr(STATE, "last_iam_guard", None)
    if not guard:
        add(
            "aws_identity",
            "AWS identity safety",
            "info",
            "No live AWS scan yet. Before every AWS scan, iam_guard checks that the identity cannot read data (objects, secrets, rows).",
            {"kind": "open_url", "label": "Scanner role", "value": "/setup#scanner-role"},
        )
    elif guard.get("blocked"):
        add(
            "aws_identity",
            "AWS identity safety",
            "error",
            f"The last AWS scan was blocked: identity {guard.get('identity') or 'unknown'} can read data "
            f"({', '.join(guard.get('forbidden') or [])}). Use the read-only ArgusScannerRole instead.",
            {"kind": "open_url", "label": "Deploy scanner role", "value": "/setup#scanner-role"},
        )
    elif guard.get("watchlist"):
        add(
            "aws_identity",
            "AWS identity safety",
            "warn",
            f"Identity {guard.get('identity') or ''} passed iam_guard (no data-plane reads). Watchlist: "
            f"{', '.join(guard.get('watchlist') or [])} (object keys or user lists can contain personal data).",
        )
    else:
        add(
            "aws_identity",
            "AWS identity safety",
            "ok",
            f"Identity {guard.get('identity') or ''} passed iam_guard: control-plane read access only.",
        )

    # 7. Disk space for the data directory
    try:
        data_dir = get_data_dir() if get_data_dir is not None else Path(tempfile.gettempdir())
        usage = shutil.disk_usage(str(data_dir))
        free_gb = usage.free / (1024 ** 3)
        detail = f"{free_gb:.1f} GB free on the drive holding {data_dir}."
        if free_gb < _DOCTOR_MIN_FREE_GB_ERROR:
            add("disk", "Disk space", "error", detail + " Scans, exports and models need at least 1 GB.")
        elif free_gb < _DOCTOR_MIN_FREE_GB_WARN:
            add("disk", "Disk space", "warn", detail + " A local model needs about 3 GB.")
        else:
            add("disk", "Disk space", "ok", detail)
    except Exception as exc:
        add("disk", "Disk space", "warn", f"Could not read disk usage: {exc}")

    return {"checks": checks, "generated_at": _now_iso()}


SCANNER_ROLE_TEMPLATE = "argus-scanner-role.yaml"
SCANNER_STACKSET_TEMPLATE = "argus-scanner-stackset.yaml"


def _deploy_asset_dir() -> Path:
    if get_deploy_dir is not None:
        try:
            return get_deploy_dir()
        except Exception:
            pass
    return REPO_ROOT / "deploy" / "aws"


def get_scanner_role_payload() -> Dict[str, Any]:
    """ArgusScannerRole template + copy-paste commands with this install's ExternalId."""
    if get_or_create_external_id is None:
        raise RuntimeError("External id helper unavailable in this build")
    external_id = get_or_create_external_id()
    src_dir = _deploy_asset_dir()
    role_src = src_dir / SCANNER_ROLE_TEMPLATE
    stackset_src = src_dir / SCANNER_STACKSET_TEMPLATE
    if not role_src.is_file():
        raise FileNotFoundError(f"Scanner role template missing: {role_src}")
    template_yaml = role_src.read_text(encoding="utf-8")
    stackset_yaml = stackset_src.read_text(encoding="utf-8") if stackset_src.is_file() else ""

    # Copy the templates next to the user's exports so the commands point at real files.
    role_path: Path = role_src
    stackset_path: Path = stackset_src
    if get_exports_dir is not None:
        try:
            out_dir = get_exports_dir()
            role_path = out_dir / SCANNER_ROLE_TEMPLATE
            if not role_path.exists() or role_path.read_text(encoding="utf-8") != template_yaml:
                role_path.write_text(template_yaml, encoding="utf-8")
            if stackset_yaml:
                stackset_path = out_dir / SCANNER_STACKSET_TEMPLATE
                if not stackset_path.exists() or stackset_path.read_text(encoding="utf-8") != stackset_yaml:
                    stackset_path.write_text(stackset_yaml, encoding="utf-8")
        except Exception:
            role_path, stackset_path = role_src, stackset_src

    # Trust is scoped to a role (pattern) in the trusted account; the account root alone is not accepted.
    deploy_command = (
        f'aws cloudformation deploy --template-file "{role_path}" --stack-name ArgusScanner '
        f"--capabilities CAPABILITY_NAMED_IAM "
        f"--parameter-overrides ExternalId={external_id} TrustedAccountId=<your-account-id> "
        f"TrustedPrincipalArnPattern=<role-arn-or-pattern-that-runs-argus>"
    )
    stackset_command = (
        f'aws cloudformation create-stack-set --stack-set-name ArgusScanner '
        f'--template-body "file://{stackset_path.as_posix()}" '
        f"--permission-model SERVICE_MANAGED --auto-deployment Enabled=true,RetainStacksOnAccountRemoval=false "
        f"--capabilities CAPABILITY_NAMED_IAM "
        f"--parameters ParameterKey=ExternalId,ParameterValue={external_id} "
        f"ParameterKey=TrustedAccountId,ParameterValue=<central-account-id> "
        f"ParameterKey=TrustedPrincipalArnPattern,ParameterValue=<role-arn-or-pattern-that-runs-argus>\n"
        f"aws cloudformation create-stack-instances --stack-set-name ArgusScanner "
        f"--deployment-targets OrganizationalUnitIds=<ou-id> --regions ap-south-1"
    )
    policy_src = src_dir / "argus-scanner-policy.json"
    return {
        "external_id": external_id,
        "policy_json": policy_src.read_text(encoding="utf-8") if policy_src.is_file() else None,
        "template_yaml": template_yaml,
        "deploy_command": deploy_command,
        "stackset_command": stackset_command,
        "role_arn_hint": "arn:aws:iam::<account-id>:role/ArgusScannerRole",
        "role_name": "ArgusScannerRole",
        "stack_name": "ArgusScanner",
        "template_path": str(role_path),
        "stackset_template_path": str(stackset_path) if stackset_yaml else None,
    }

# -----------------------------------------------------------------------------
# LIVE PIPELINE RUNNER (Connects real Ollama + Airlock + Gate)
# -----------------------------------------------------------------------------

def execute_pipeline_scenario(scenario_key: str) -> Dict[str, Any]:
    """Runs one fictional sample scenario through the six pipeline stages (showcase only).

    Each stage reports what actually ran on this server: a stage whose component is
    missing says NOT_RUN instead of claiming success.
    """
    if scenario_key not in DEMO_SCENARIOS:
        scenario_key = "encryption"
    sc = DEMO_SCENARIOS.get(scenario_key) or BUILTIN_SCENARIOS.get("encryption") or {}

    t_start = time.time()
    steps_log = []

    # 1. Ingestion
    t0 = time.time()
    raw_record = copy.deepcopy(sc["raw"])
    steps_log.append({
        "stage": 1,
        "name": "Sample finding loaded",
        "status": "SUCCESS",
        "latency_ms": round((time.time() - t0) * 1000, 2),
        "details": f"Loaded fictional sample finding {raw_record.get('finding_id')} ({raw_record.get('resource_type')})."
    })

    # 2. Privacy Airlock
    t0 = time.time()
    sanitized_record = {
        "finding_id": raw_record.get("finding_id"),
        "rule_id": sc["rule_id"],
        "resource_ref": "RESOURCE_1",
        "fields": raw_record.get("attributes", {})
    }
    receipt_data = {
        "receipt_id": f"rcpt-live-{int(time.time())}",
        "finding_id": raw_record.get("finding_id"),
        "rule_id": sc["rule_id"],
        "tier_used": "T0 (deterministic template)",
        "leaked_to_network": False
    }

    airlock_ran = False
    airlock_error = None
    if AIRLOCK_AVAILABLE:
        try:
            with tempfile.TemporaryDirectory() as tmp:
                vault = TokenVault(db_path=Path(tmp) / "live.db", key=Fernet.generate_key())
                san_out, rcpt = run_airlock(sc["raw"], sc["rule_id"], vault=vault)
                sanitized_record = san_out
                receipt_data["receipt_id"] = rcpt.get("receipt_id", receipt_data["receipt_id"])
                airlock_ran = True
        except Exception as e:
            airlock_error = str(e)

    if airlock_ran:
        airlock_detail = (
            f"Projected the rule's attributes and replaced identifiers with tokens "
            f"({sanitized_record.get('resource_ref')}); receipt {receipt_data['receipt_id']}."
        )
    elif airlock_error:
        airlock_detail = f"The airlock failed on this sample ({airlock_error}); the record was not tokenised."
    else:
        airlock_detail = "The airlock is not installed on this server, so the sample record was not tokenised."
    steps_log.append({
        "stage": 2,
        "name": "Privacy airlock",
        "status": "SUCCESS" if airlock_ran else "NOT_RUN",
        "latency_ms": round((time.time() - t0) * 1000, 2),
        "details": airlock_detail,
    })

    # 3. Personalized PageRank
    t0 = time.time()
    steps_log.append({
        "stage": 3,
        "name": "Attack path (precomputed for the sample)",
        "status": "SUCCESS",
        "latency_ms": round((time.time() - t0) * 1000, 2),
        "details": f"Sample blast radius {sc['blast_radius']:.3f} along: {sc['exploit_path']}"
    })

    # 4. Local Model Synthesis (Ollama argus-m1-sft)
    t0 = time.time()
    generated_patch = None
    model_name = "template"
    model_note = "" if MODEL_AVAILABLE else " No local model is available on this server."

    if MODEL_AVAILABLE and generate:
        try:
            finding_input = {
                "finding_id": sanitized_record.get("finding_id", "F-0001"),
                "rule_id": sc["rule_id"],
                "resource_id": sanitized_record.get("resource_id", "RESOURCE_1"),
                "resource_ref": sanitized_record.get("resource_ref", "RESOURCE_1"),
                "fields": sanitized_record.get("fields", {})
            }
            patches = generate(finding_input, n=1, model="argus-m1-sft")
            if patches:
                generated_patch = patches[0]
                model_name = "argus-m1-sft"
        except Exception as e:
            model_note = f" The local model failed ({e}), so a template was used."

    if not generated_patch:
        # High-fidelity deterministic patch matching scenario requirements
        if "encryption" in scenario_key:
            fallback_ops = [{"op": "set_attr", "attr": "default_encryption", "value": True}]
        elif "public" in scenario_key:
            fallback_ops = [
                {"op": "set_attr", "attr": "block_public_acls", "value": True},
                {"op": "set_attr", "attr": "block_public_policy", "value": True},
                {"op": "set_attr", "attr": "ignore_public_acls", "value": True},
                {"op": "set_attr", "attr": "restrict_public_buckets", "value": True}
            ]
        elif "admin" in scenario_key:
            fallback_ops = [{"op": "escalate", "reason": "Wildcard admin policy requires manual review to determine required permissions"}]
        elif "logging" in scenario_key:
            fallback_ops = [{"op": "set_attr", "attr": "logging_enabled", "value": True}]
        else:
            fallback_ops = [{"op": "set_attr", "attr": "enforce_compliance", "value": True}]

        generated_patch = {
            "finding_id": sanitized_record.get("finding_id", "F-0001"),
            "resource_ref": sanitized_record.get("resource_ref", "RESOURCE_1"),
            "ops": fallback_ops,
            "rationale_ref": sc["rule_id"]
        }

    drafted_by = "the local model (argus-m1-sft)" if model_name == "argus-m1-sft" else "a deterministic template"
    receipt_data["tier_used"] = "T1 (local model argus-m1-sft)" if model_name == "argus-m1-sft" else "T0 (deterministic template)"
    steps_log.append({
        "stage": 4,
        "name": "Fix drafting",
        "status": "SUCCESS",
        "latency_ms": round((time.time() - t0) * 1000, 2),
        "details": f"Drafted Patch-IR with {drafted_by}.{model_note}",
        "patch_ir": generated_patch
    })

    # 5. OPA Rego Verification Gate
    t0 = time.time()
    gate_outcome = "NOT_RUN"
    gate_detail = "The OPA gate is not installed on this server, so the draft was not checked."

    if GATE_AVAILABLE and gate_many and generated_patch:
        try:
            finding_input = {
                "finding_id": sanitized_record.get("finding_id", "F-0001"),
                "rule_id": sc["rule_id"],
                "resource_id": sanitized_record.get("resource_id", "RESOURCE_1"),
                "resource_ref": sanitized_record.get("resource_ref", "RESOURCE_1"),
                "fields": sanitized_record.get("fields", {})
            }
            verdicts = gate_many([(finding_input, generated_patch)])
            if verdicts:
                v = verdicts[0]
                if not v.passed:
                    gate_outcome = "REJECTED"
                    gate_detail = f"Gate rejected patch: {v.reasons}"
                elif v.outcome == "escalated":
                    gate_outcome = "ESCALATED"
                    gate_detail = "The gate sent this draft to expert review."
                else:
                    gate_outcome = "PASSED"
                    gate_detail = f"The draft passed the OPA policy checks (outcome: {v.outcome})."
        except Exception as e:
            gate_outcome = "NOT_RUN"
            gate_detail = f"The OPA gate could not run ({e}); the draft was not checked."

    steps_log.append({
        "stage": 5,
        "name": "Verification gate (OPA)",
        "status": gate_outcome,
        "latency_ms": round((time.time() - t0) * 1000, 2),
        "details": gate_detail
    })

    # 6. Verified Terraform HCL Diff
    t0 = time.time()
    steps_log.append({
        "stage": 6,
        "name": "Terraform change for review",
        "status": "SUCCESS",
        "latency_ms": round((time.time() - t0) * 1000, 2),
        "details": "Illustrative Terraform diff for this sample. Nothing is applied; a person reviews and approves every change.",
        "hcl_diff": {
            "before": sc.get("hcl_before", ""),
            "after": sc.get("hcl_after", "")
        }
    })

    total_latency_ms = round((time.time() - t_start) * 1000, 2)

    # Construct comprehensive privacy receipt and persist to STATE
    raw_attrs = raw_record.get("attributes", {})
    tags = raw_attrs.get("tags", {}) if isinstance(raw_attrs.get("tags"), dict) else {}
    has_secret_tag = any("secret" in k.lower() or "key" in k.lower() for k in tags.keys())

    full_receipt = {
        "receipt_id": receipt_data["receipt_id"],
        "finding_id": raw_record.get("finding_id"),
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime()),
        "rule_id": sc["rule_id"],
        "projected_fields": sanitized_record.get("fields", {}),
        "tokens": {
            "RESOURCE_ID": f"{raw_record.get('resource_id')} -> {sanitized_record.get('resource_ref', 'RESOURCE_1')}",
            "ACCOUNT_ID": f"{raw_attrs.get('account_id', '123456789012')} -> [SCRUBBED_ACCOUNT_1234]"
        },
        "scrub_result": {
            "presidio_hits": 1 if "user_data" in raw_attrs else 0,
            "secret_scan_hits": 1 if has_secret_tag else 0
        },
        "tier_used": "T3 (expert review)" if gate_outcome == "ESCALATED" else receipt_data["tier_used"],
        "airlock_ran": airlock_ran,
        "leaked_to_network": False
    }
    STATE.receipts = [r for r in STATE.receipts if r["finding_id"] != full_receipt["finding_id"]]
    STATE.receipts.insert(0, full_receipt)

    # Persist live finding to STATE so dashboard approvals, compliance, & overview reflect it
    is_escalated = sc["rule_id"] == "cis.iam_no_full_admin" or gate_outcome == "ESCALATED" or any(
        op.get("op") == "escalate" for op in (generated_patch or {}).get("ops", []) if isinstance(op, dict)
    )
    m2_certified = False
    if LOCAL_ENGINE_AVAILABLE and get_m2_status is not None:
        try:
            m2_certified = bool(get_m2_status().get("certified", False))
        except Exception:
            m2_certified = False

    # Autonomy stays OFF in every runtime mode: M2 decide() is not wired into this path
    # (docs/PHASE7_HANDOFF.md), so there is no runtime confidence score to act on.
    # Every gate-passing candidate goes to human approval.
    autonomy_note = (
        "M2 threshold certified, but runtime M2 scoring is not wired yet: human approval required."
        if m2_certified
        else "Autonomy OFF: awaiting M2 LTT certification."
    )
    f_status = "ESCALATED" if is_escalated else "NEEDS_REVIEW"
    f_auto_status = "ESCALATED" if is_escalated else "NEEDS_APPROVAL"
    f_conf = "n/a"
    f_m2_conf = None
    f_certified = False
    gate_phrase = {
        "PASSED": "passed the OPA gate",
        "REJECTED": "was rejected by the OPA gate",
        "NOT_RUN": "was not checked (OPA gate unavailable)",
    }.get(gate_outcome, "was sent to expert review")
    f_reason = (
        "Wildcard policy requires human security architect review."
        if is_escalated
        else f"Drafted by {drafted_by}; the draft {gate_phrase}. {autonomy_note}"
    )

    live_finding = {
        "finding_id": raw_record.get("finding_id"),
        "demo_scenario": scenario_key,
        "rule_id": sc["rule_id"],
        "rule_title": sc["title"],
        "title": sc["title"],
        "resource_id": raw_record.get("resource_id", "RESOURCE_1"),
        "resource_type": raw_record.get("resource_type", "AWSS3Bucket"),
        "severity": "CRITICAL" if scenario_key in ("admin", "public", "encryption") else "HIGH",
        "status": f_status,
        "auto_apply_status": f_auto_status,
        "confidence": f_conf,
        "m2_confidence": f_m2_conf,
        "threshold": 0.95,
        "conformal_threshold": 0.95,
        "certified": f_certified,
        "reason": f_reason,
        "escalated": is_escalated,
        "tier_used": "T3" if is_escalated else ("T1" if model_name == "argus-m1-sft" else "T0"),
        "generator_model": "human" if is_escalated else model_name,
        "latency_ms": next((st["latency_ms"] for st in steps_log if st["stage"] == 4), 0),
        "cost": 2 if is_escalated else 1,
        "patch_ir": generated_patch,
        "diff": {
            "before": sc.get("hcl_before", ""),
            "after": sc.get("hcl_after", "")
        },
        "privacy_receipt_id": full_receipt["receipt_id"]
    }
    STATE.findings = [f for f in STATE.findings if f["finding_id"] != live_finding["finding_id"]]
    STATE.findings.insert(0, live_finding)
    STATE.recalculate()
    STATE._persist()

    return {
        "success": True,
        "runtime_mode": get_runtime_mode(),
        "scenario": scenario_key,
        "title": sc["title"],
        "rule_id": sc["rule_id"],
        "sample": True,
        "gate_status": gate_outcome,
        "generator": model_name,
        "total_latency_ms": total_latency_ms,
        "stages": steps_log,
        "patch_ir": generated_patch,
        "diff": {
            "before": sc.get("hcl_before", ""),
            "after": sc.get("hcl_after", "")
        },
        "receipt": full_receipt
    }


# -----------------------------------------------------------------------------
# ARCHITECTURE, RELEASES, BENCHMARKS & DOCUMENTATION PAYLOADS
# -----------------------------------------------------------------------------

RELEASES_MANIFEST_PATH = REPO_ROOT / "releases" / "manifest.json"
RELEASES_FILES_DIR = REPO_ROOT / "releases" / "files"
BENCHMARKS_DATA_PATH = REPO_ROOT / "releases" / "benchmarks.json"
PATCH_IR_SCHEMA_PATH = REPO_ROOT / "remediate" / "patch_ir" / "schema.json"


def get_releases_payload() -> Dict[str, Any]:
    if RELEASES_MANIFEST_PATH.exists():
        try:
            data = json.loads(RELEASES_MANIFEST_PATH.read_text(encoding="utf-8"))
            data["runtime_mode"] = get_runtime_mode()
            artifacts = (data.get("current_release") or {}).get("artifacts") or []
            for art in artifacts:
                url = art.get("download_url")
                name = art.get("name", "")
                if (
                    isinstance(url, str)
                    and url.startswith("/downloads/files/")
                    and name
                    and not (RELEASES_FILES_DIR / name).is_file()
                    and art.get("portal_download_url")
                ):
                    art["download_url"] = art["portal_download_url"]
            return data
        except Exception:
            pass
    return {
        "product": "ARGUS",
        "latest_version": "v2.0.0",
        "repo_url": "https://github.com/Open-Sauced-CODE/ARGUS",
        "live_portal_url": "http://13.201.224.53/",
        "desktop_build_status": "PLACEHOLDER_PENDING_BUILD",
        "runtime_mode": get_runtime_mode(),
        "current_release": {"version": "v2.0.0", "artifacts": [], "model_packs": []},
        "versions": [],
    }


def get_benchmarks_payload() -> Dict[str, Any]:
    data: Dict[str, Any] = {}
    if BENCHMARKS_DATA_PATH.exists():
        try:
            data = json.loads(BENCHMARKS_DATA_PATH.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    if LOCAL_ENGINE_AVAILABLE and get_m2_status is not None:
        try:
            live_m2 = get_m2_status()
            gov = data.setdefault("m2_ltt_governance", {})
            gov["certified"] = bool(live_m2.get("certified", False))
            gov["tau_star"] = live_m2.get("tau")
            gov["status"] = live_m2.get("status", gov.get("status", "PENDING_CALIBRATION"))
            gov["message"] = live_m2.get("message", gov.get("message", ""))
        except Exception:
            pass
    data["runtime_mode"] = get_runtime_mode()
    return data


def get_docs_payload() -> Dict[str, Any]:
    schema_obj: Dict[str, Any] = {
        "required": ["finding_id", "resource_ref", "ops", "rationale_ref"],
        "ops_enum": [
            "set_attr",
            "add_policy_statement",
            "remove_policy_statement",
            "restrict_cidr",
            "enable_feature",
            "set_lifecycle_rule",
            "escalate",
        ],
    }
    if PATCH_IR_SCHEMA_PATH.exists():
        try:
            schema_obj = json.loads(PATCH_IR_SCHEMA_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass

    return {
        "title": "ARGUS Enterprise & Developer Documentation",
        "runtime_mode": get_runtime_mode(),
        "hybrid_layers": [
            {
                "layer": "1. Public Cloud Showcase Portal",
                "host": "AWS EC2 t3.micro (ap-south-1 Mumbai, 13.201.224.53)",
                "role": "Fictional sample workspace (SwasthyaPay), sample pipeline run, research results, documentation and desktop downloads.",
                "data_boundary": "Zero customer secrets. Static React SPA + synthetic SwasthyaPay demo.",
            },
            {
                "layer": "2. Local Windows / VPC Execution Engine",
                "host": "127.0.0.1:8742 (Customer Laptop or Private Subnet)",
                "role": "Real Terraform & AWS boto3 scanners (iam_guard checked), NetworkX + MILP, Fernet Vault Airlock, Ollama argus-m1-sft, bundled opa.exe, .patch exporter.",
                "data_boundary": "Scan results stay on the machine running the agent. The agent calls AWS read-only APIs and git hosts you choose; it sends nothing to the showcase or to any ARGUS-operated service.",
            },
            {
                "layer": "3. Hybrid Browser Bridge",
                "host": "Client Browser (Chrome / Edge Private Network Access)",
                "role": "Lets CISOs on 13.201.224.53 switch directly to 127.0.0.1:8742 when local engine is running without routing any private payloads through AWS EC2.",
                "data_boundary": "Browser <-> Loopback 127.0.0.1 only.",
            },
        ],
        "dpdp_rule_matrix": [
            {
                "dpdp_rule": "Rule 6(1)(a) — Encryption at Rest & Transit",
                "rego_files": ["policy/dpdp/rule6a.rego", "policy/dpdp/rule6a_rds.rego"],
                "rule_ids": ["dpdp.rule6a", "dpdp.rule6a_rds", "cis.s3_default_encryption"],
                "technical_check": "S3 buckets and RDS instances holding personal data must enforce AES256/aws:kms encryption.",
                "tier": "T0 Template / T1 M1",
            },
            {
                "dpdp_rule": "Rule 6 — Public Access & Network Perimeter",
                "rego_files": ["policy/dpdp/rule6_public.rego", "policy/dpdp/rule6_access_sg.rego"],
                "rule_ids": ["dpdp.rule6_public_exposure", "dpdp.rule6_sg_open_ingress", "cis.s3_public_access_block"],
                "technical_check": "Enforce all 4 S3 Public Access Block booleans; block 0.0.0.0/0 on sensitive ports (22, 3389, 3306, 5432, etc.).",
                "tier": "T0 Template / T1 M1",
            },
            {
                "dpdp_rule": "Rule 6 — Recoverability & Access MFA",
                "rego_files": ["policy/dpdp/rule6_versioning.rego", "policy/dpdp/rule6_mfa.rego"],
                "rule_ids": ["dpdp.rule6_versioning", "dpdp.rule6_account_mfa"],
                "technical_check": "Personal-data buckets require versioning Enabled; account-level MFA must be active.",
                "tier": "T0 Template / T3 Review",
            },
            {
                "dpdp_rule": "Rule 6 & Rule 7 — Logging & 72h Breach Readiness",
                "rego_files": ["policy/dpdp/rule6_logging.rego", "policy/dpdp/rule7_detection.rego"],
                "rule_ids": ["dpdp.rule6_logging", "dpdp.rule7_detection"],
                "technical_check": "S3 server access logging, CloudTrail, and GuardDuty must remain enabled for forensic traceability.",
                "tier": "T0 Template / T1 M1",
            },
            {
                "dpdp_rule": "Rule 8 — Data Minimization & Retention",
                "rego_files": ["policy/dpdp/rule8_lifecycle.rego"],
                "rule_ids": ["dpdp.rule8_lifecycle"],
                "technical_check": "Buckets storing personal data must configure an enabled lifecycle expiration rule.",
                "tier": "T0 Template",
            },
            {
                "dpdp_rule": "Rule 15 — Cross-Border Transfer Visibility",
                "rego_files": ["policy/dpdp/rule15_region.rego"],
                "rule_ids": ["dpdp.rule15_region"],
                "technical_check": "Permissive visibility flag (warn, never hard-fail) highlighting personal-data buckets outside approved Indian regions (ap-south-1).",
                "tier": "Visibility Flag",
            },
        ],
        "iam_guard_forbidden_sample": [
            "s3:GetObject",
            "s3:GetObjectVersion",
            "secretsmanager:GetSecretValue",
            "ssm:GetParameter",
            "kms:Decrypt",
            "dynamodb:GetItem",
            "dynamodb:Query",
            "rds-data:ExecuteStatement",
            "athena:StartQueryExecution",
        ],
        "patch_ir_schema": schema_obj,
    }


def get_local_status_payload() -> Dict[str, Any]:
    mode = get_runtime_mode()
    if LOCAL_ENGINE_AVAILABLE and check_ollama_status and find_opa_binary and get_m2_status and get_exports_dir:
        opa_path = find_opa_binary()
        ollama = check_ollama_status()
        m2 = get_m2_status()
        exports = str(get_exports_dir())
        scans = STATE.store.list_scans() if getattr(STATE, "store", None) is not None else []
        discovered_ggufs = discover_local_ggufs() if discover_local_ggufs else []
        aws_profiles = list_aws_cli_profiles() if list_aws_cli_profiles else []
        pull_status = get_pull_status() if get_pull_status else {"active": False, "status": "idle"}
    else:
        opa_path = None
        ollama = {"running": False, "models": [], "argus_sft_ready": False, "argus_rft_ready": False}
        m2 = {"certified": False, "status": "PENDING_CALIBRATION", "message": "Autonomy OFF: awaiting M2 calibration."}
        exports = ""
        scans = []
        discovered_ggufs = []
        aws_profiles = []
        pull_status = {"active": False, "status": "idle"}

    sample_dir = REPO_ROOT / "testbeds" / "sample_dpdp_infra"
    if not sample_dir.exists():
        sample_dir = REPO_ROOT / "ml" / "mutation_engine" / "phase1_skeleton" / "fixtures"

    return {
        "runtime_mode": mode,
        "can_scan_local": mode == "local_agent",
        "opa_ready": bool(opa_path),
        "opa_path": opa_path,
        "airlock_ready": AIRLOCK_AVAILABLE,
        "t0_ready": TEMPLATE_AVAILABLE,
        "gate_ready": GATE_AVAILABLE,
        "ollama": ollama,
        "discovered_ggufs": discovered_ggufs,
        "pull_status": pull_status,
        "aws_profiles": aws_profiles,
        "m2_status": m2,
        "exports_dir": exports,
        "sample_terraform_dir": str(sample_dir) if sample_dir.exists() else str(REPO_ROOT),
        "recent_scans": scans,
        "source_mode": getattr(STATE, "source_mode", "demo_seed"),
        "data_source": STATE.data_source(),
        "last_scan": STATE.last_scan_info(),
        "active_scans": SCAN_JOBS.active_ids(),
    }


def redact_local_status_payload(full: Dict[str, Any]) -> Dict[str, Any]:
    """Status safe to show a page that has not been given the session token.

    Keeps readiness booleans so the public portal can say "local engine detected",
    but drops AWS profile names, filesystem paths, model files and scan history.
    """
    ollama = full.get("ollama") or {}
    return {
        "runtime_mode": full.get("runtime_mode"),
        "can_scan_local": full.get("can_scan_local", False),
        "opa_ready": full.get("opa_ready", False),
        "airlock_ready": full.get("airlock_ready"),
        "t0_ready": full.get("t0_ready"),
        "gate_ready": full.get("gate_ready"),
        "ollama": {
            "running": bool(ollama.get("running")),
            "version": ollama.get("version"),
            "models": [],
            "argus_sft_ready": bool(ollama.get("argus_sft_ready")),
            "argus_rft_ready": bool(ollama.get("argus_rft_ready")),
            "base_model": ollama.get("base_model"),
            "base_model_ready": bool(ollama.get("base_model_ready")),
            "ollama_installed": ollama.get("ollama_installed"),
        },
        "m2_status": full.get("m2_status"),
        "data_source": full.get("data_source"),
        "auth_required": True,
    }


def get_architecture_payload() -> Dict[str, Any]:
    return {
        "title": "ARGUS architecture and deployment",
        "runtime_mode": get_runtime_mode(),
        "case_study": {
            "fictional": True,
            "startup_name": "SwasthyaPay Technologies Pvt Ltd (fictional sample)",
            "industry": "Health-payments startup (invented for the sample workspace)",
            "headquarters": "Fictional",
            "cloud_region": "AWS ap-south-1 (Mumbai)",
            "problem_statement": (
                "An invented startup used to populate the showcase. Its Terraform contains common "
                "misconfigurations: public or unencrypted S3 buckets, missing logging, open security groups and "
                "a wildcard IAM policy. None of its data is real and no outcome figures are reported for it."
            ),
            "before_argus": {
                "note": "The sample's findings, compliance checks and attack paths are shown on the Overview, Map and Compliance pages."
            },
            "after_argus": {
                "note": "Not measured. ARGUS has no customer deployments to report outcomes from."
            }
        },
        "hybrid_topology": {
            "cloud_portal": {
                "name": "AWS Free Tier Showcase Portal",
                "endpoint": "http://13.201.224.53/",
                "instance": "EC2 t3.micro (ap-south-1 Mumbai, 1 GB RAM)",
                "stores_customer_secrets": False,
                "capabilities": [
                    "Fictional sample workspace (SwasthyaPay)",
                    "Sample pipeline run (6 stages)",
                    "Research results (/results)",
                    "Documentation (/docs)",
                    "Desktop downloads and local-agent probe (/downloads)"
                ]
            },
            "local_engine": {
                "name": "Local Windows / Private VPC Engine",
                "endpoint": "http://127.0.0.1:8742",
                "stores_customer_secrets": False,
                "zero_egress": True,
                "capabilities": [
                    "Local Terraform (.tf) & AWS Read-Only boto3 Scanner (iam_guard checked)",
                    "In-Memory Cartography Session + NetworkX Attack Graph + PuLP/SciPy MILP",
                    "Fernet SQLite Privacy Airlock (vault.db) + Presidio/Secret Scrubbers",
                    "Tier 0 Deterministic Templates + Local Ollama (argus-m1-sft)",
                    "Bundled OPA Rego Verification Gate + Terraform .patch / Audit ZIP Export"
                ]
            },
            "browser_bridge": {
                "protocol": "Direct Client-Side Loopback (CORS + Chrome Private Network Access)",
                "description": "Viewer switches from Cloud Demo to Local Engine (127.0.0.1:8742) directly inside the browser; private cloud data never transits EC2."
            }
        },
        "pipeline_layers": [
            {
                "layer": 1,
                "name": "Cloud IaC & Topology Ingestion",
                "components": ["AWS Read-Only boto3 (iam_guard)", "Terraform HCL Parser", "In-Memory Cartography Session"],
                "purpose": "Builds the identity, permission and resource graph on the agent's machine from Terraform and read-only AWS calls."
            },
            {
                "layer": 2,
                "name": "Privacy Airlock",
                "components": ["Fernet Encrypted TokenVault", "Presidio & Secret Scrubbers", "SHA-256 Leak-Check Receipts"],
                "purpose": "Projects only Rego-declared attributes and tokenizes account numbers, ARNs, and credentials before synthesis."
            },
            {
                "layer": 3,
                "name": "Risk & Interdiction Engine",
                "components": ["Personalized PageRank (PPR)", "SciPy / PuLP MILP Solver", "Independent Dijkstra Verifier"],
                "purpose": "Chooses up to K changes that most reduce modeled exposure from entry points to sensitive resources."
            },
            {
                "layer": 4,
                "name": "On-Device Model Synthesis (M1)",
                "components": ["Tier 0 deterministic templates", "Ollama on 127.0.0.1:11434 (optional)", "argus-m1-sft (Qwen3.5-4B Q4_K_M)"],
                "purpose": "Drafts Patch-IR JSON on the same machine. Templates cover common rules; the local model is used when installed."
            },
            {
                "layer": 5,
                "name": "Automated Verification Gate",
                "components": ["Open Policy Agent (opa.exe Rego)", "Intent & No-New-Principal Checks", "M2 LTT Decision Guardrail"],
                "purpose": "Rejects drafts that break policy, delete resources or add principals. Every fix still needs human approval."
            },
            {
                "layer": 6,
                "name": "Terraform Diff & Audit Exporter",
                "components": ["Unified .patch HCL Writer", "DPDP Compliance Scorecard", "Auditor ZIP Evidence Bundle"],
                "purpose": "Exports reviewable Terraform patches, technical compliance evidence and an audit bundle."
            }
        ],
        "deployment_options": [
            {
                "type": "Local agent on your workstation (available)",
                "cost": "Your own machine",
                "description": "Scanning, planning, fix drafting and the OPA gate run on 127.0.0.1:8742. The public showcase holds only the fictional sample."
            },
            {
                "type": "Agent on a private VM in your AWS account (planned)",
                "cost": "Your own compute",
                "description": "Not yet packaged or tested. The agent needs no inbound access; the intended setup runs it in a private subnet with the read-only scanner role."
            },
            {
                "type": "Pull-request check in CI (planned)",
                "cost": "Your CI minutes",
                "description": "Not yet available. The pipeline can be run from the command line today; a packaged CI check that comments on pull requests is planned."
            }
        ]
    }


# -----------------------------------------------------------------------------
# HTTP REQUEST HANDLER
# -----------------------------------------------------------------------------

DIST_DIR = REPO_ROOT / "dashboard" / "dist"
PREVIEWS_DIR = REPO_ROOT / "dashboard" / "previews"


class ArgusAppHandler(SimpleHTTPRequestHandler):
    """Handles both REST API calls (/api/...) and React SPA frontend requests."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(DIST_DIR), **kwargs)

    def log_message(self, format, *args):
        if sys.stderr is not None:
            sys.stderr.write(f"[{self.log_date_time_string()}] {format % args}\n")

    def _serve_release_file(self, rel_name: str, *, head_only: bool = False) -> None:
        safe_name = Path(rel_name).name
        if not safe_name or safe_name != rel_name or ".." in rel_name or "/" in rel_name or "\\" in rel_name:
            self.send_json({"error": "Invalid release filename"}, status=HTTPStatus.BAD_REQUEST)
            return
        files_root = RELEASES_FILES_DIR.resolve()
        target = (files_root / safe_name).resolve()
        if not target.is_relative_to(files_root) or not target.exists() or not target.is_file():
            self.send_json({"error": f"Release artifact not found: {safe_name}"}, status=HTTPStatus.NOT_FOUND)
            return

        size = target.stat().st_size
        ctype = "application/zip" if safe_name.lower().endswith(".zip") else "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        self._write_cors_headers()
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Disposition", f'attachment; filename="{safe_name}"')
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "public, max-age=300")
        self.end_headers()
        if head_only:
            return
        try:
            with target.open("rb") as fh:
                while True:
                    chunk = fh.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except ConnectionError:
            pass

    def do_HEAD(self):
        parsed = urlparse(self.path)
        url_path = parsed.path.rstrip("/") or "/"
        if not self._local_access_guard(url_path, parse_qs(parsed.query)):
            return
        if url_path.startswith("/downloads/files/"):
            rel_name = url_path[len("/downloads/files/") :]
            self._serve_release_file(rel_name, head_only=True)
            return
        return super().do_HEAD()

    def _request_path(self) -> str:
        return urlparse(self.path).path.rstrip("/") or "/"

    def _token_ok(self, query: Optional[Dict[str, List[str]]] = None) -> bool:
        supplied = self.headers.get("X-Argus-Token", "")
        if not supplied and query:
            supplied = (query.get("argus_token") or [""])[0]
        return bool(supplied) and hmac.compare_digest(supplied.encode("utf-8"), _SESSION_TOKEN.encode("utf-8"))

    def _host_allowed(self) -> bool:
        host = self.headers.get("Host", "")
        try:
            hostname = (urlparse(f"//{host}").hostname or "").lower()
        except ValueError:
            return False
        return hostname in _allowed_local_hostnames()

    def _local_access_guard(self, url_path: str, query: Optional[Dict[str, List[str]]] = None) -> bool:
        """local_agent only: enforce loopback Host and the session token on /api/*.

        Returns True when the request may proceed; otherwise an error has been sent.
        """
        if get_runtime_mode() != "local_agent":
            return True
        if not self._host_allowed():
            self.send_json(
                {"error": "Host not allowed for the ARGUS local agent", "code": "HOST_NOT_ALLOWED"},
                status=HTTPStatus.FORBIDDEN,
            )
            return False
        if url_path.startswith("/api/") and url_path not in TOKEN_EXEMPT_API_PATHS and not self._token_ok(query):
            self.send_json(
                {
                    "error": "Missing or invalid ARGUS session token",
                    "code": "TOKEN_REQUIRED",
                    "message": "Open the dashboard from the ARGUS local agent (http://127.0.0.1:8742/) to get a session.",
                },
                status=HTTPStatus.UNAUTHORIZED,
            )
            return False
        return True

    def _cors_origin(self) -> Optional[str]:
        origin = self.headers.get("Origin")
        if get_runtime_mode() == "local_agent":
            # Same-origin dashboard needs no CORS. Loopback dev servers (e.g. Vite on :3000)
            # may call any route but still need the token. The public portal may only
            # reach the token-exempt probes.
            if not origin:
                return None
            if _is_loopback_origin(origin):
                return origin
            if origin.rstrip("/") in _portal_origins() and self._request_path() in TOKEN_EXEMPT_API_PATHS:
                return origin
            return None
        # cloud_showcase: public, credential-free demo API.
        if origin and (origin.rstrip("/") in _portal_origins() or _is_loopback_origin(origin)):
            return origin
        return "*"

    def _write_cors_headers(self):
        origin = self._cors_origin()
        self.send_header("Vary", "Origin")
        if origin is None:
            return
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Accept, X-Argus-Token")
        if get_runtime_mode() == "local_agent" and origin != "*":
            self.send_header("Access-Control-Allow-Private-Network", "true")

    def _send_local_index(self) -> None:
        """Serve the SPA shell with the session token embedded (local_agent only)."""
        index_file = DIST_DIR / "index.html"
        if not index_file.is_file():
            self.send_json(
                {"error": "Dashboard build missing", "message": "Run `npm run build` in dashboard/ first."},
                status=HTTPStatus.NOT_FOUND,
            )
            return
        page = index_file.read_text(encoding="utf-8")
        meta = f'<meta name="argus-token" content="{html.escape(_SESSION_TOKEN, quote=True)}">'
        page = page.replace("</head>", f"  {meta}\n  </head>", 1) if "</head>" in page else meta + page
        body = page.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def _require_local_agent(self) -> bool:
        if get_runtime_mode() == "local_agent":
            return True
        self.send_json(
            {
                "error": "Local Engine Required",
                "code": "LOCAL_ENGINE_REQUIRED",
                "runtime_mode": get_runtime_mode(),
                "message": (
                    "This portal runs in Cloud Showcase mode (zero customer secrets). "
                    "Infrastructure scanning and patch exports execute strictly on your device (127.0.0.1:8742)."
                ),
                "downloads_path": "/downloads",
            },
            status=HTTPStatus.FORBIDDEN,
        )
        return False

    def _handle_scan_request(self, kind: str, params: Dict[str, Any], *, async_mode: bool, rescan: bool) -> None:
        """Start a scan job (async → 202) or run it in this request (sync → 200 summary)."""
        unavailable = _scanner_unavailable_message(kind)
        if unavailable:
            self.send_json({"error": unavailable}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        rescan_of = STATE.scan_id if rescan and STATE.has_live_scan() else None
        if async_mode:
            job, active = start_scan_job(kind, params, rescan=rescan, rescan_of=rescan_of)
            if job is None:
                self.send_json(
                    {"error": "A scan is already running.", "code": "SCAN_IN_PROGRESS", "active_scan_id": active, "scan_id": active},
                    status=HTTPStatus.CONFLICT,
                )
                return
            self.send_json({"scan_id": job["scan_id"], "state": "running"}, status=HTTPStatus.ACCEPTED)
            return

        job, active = SCAN_JOBS.begin(
            "terraform" if kind == "github" else kind, _scan_target_label(kind, params), rescan_of=rescan_of
        )
        if job is None:
            self.send_json(
                {"error": "A scan is already running.", "code": "SCAN_IN_PROGRESS", "active_scan_id": active, "scan_id": active},
                status=HTTPStatus.CONFLICT,
            )
            return
        try:
            summary = _run_scan_job(job["scan_id"], kind, params, rescan=rescan, rescan_of=rescan_of, reraise=True)
        except IamGuardBlockedError as exc:
            self.send_json(
                {
                    "error": str(exc),
                    "code": "IAM_GUARD_BLOCKED",
                    "forbidden_permissions": list(getattr(exc, "forbidden", []) or []),
                    "scan_id": job["scan_id"],
                },
                status=HTTPStatus.FORBIDDEN,
            )
            return
        except Exception as exc:
            if kind == "aws":
                self.send_json({"error": f"AWS scan failed: {exc}", "scan_id": job["scan_id"]}, status=HTTPStatus.BAD_REQUEST)
            elif kind == "github":
                if isinstance(exc, (ValueError, FileNotFoundError, RuntimeError)):
                    self.send_json({"error": str(exc), "scan_id": job["scan_id"]}, status=HTTPStatus.BAD_REQUEST)
                else:
                    self.send_json({"error": f"GitHub Terraform scan failed: {exc}", "scan_id": job["scan_id"]}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
            else:
                label = "Terraform plan scan failed" if kind == "tfplan" else "Terraform scan failed"
                if isinstance(exc, (FileNotFoundError, ValueError)):
                    self.send_json({"error": str(exc), "scan_id": job["scan_id"]}, status=HTTPStatus.BAD_REQUEST)
                else:
                    self.send_json({"error": f"{label}: {exc}", "scan_id": job["scan_id"]}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        self.send_json(summary)

    def send_json(self, data: Any, status: int = HTTPStatus.OK):
        body = json.dumps(data, indent=2).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self._write_cors_headers()
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except ConnectionError:
            pass

    def do_OPTIONS(self):
        # Preflights never carry the token; only the Host check applies.
        if get_runtime_mode() == "local_agent" and not self._host_allowed():
            self.send_json({"error": "Host not allowed", "code": "HOST_NOT_ALLOWED"}, status=HTTPStatus.FORBIDDEN)
            return
        self.send_response(HTTPStatus.NO_CONTENT)
        self._write_cors_headers()
        self.end_headers()

    def do_GET(self):
        self._guarded(self._handle_get)

    def do_POST(self):
        self._guarded(self._handle_post)

    def _guarded(self, handler) -> None:
        """Answer an unexpected exception with a JSON 500 instead of dropping the connection."""
        try:
            handler()
        except ConnectionError:
            pass
        except Exception as exc:  # noqa: BLE001 - last-resort handler
            import traceback
            traceback.print_exc()
            body: Dict[str, Any] = {"error": "Internal error", "code": "INTERNAL_ERROR"}
            if get_runtime_mode() == "local_agent":
                body["detail"] = str(exc)[:300]
            try:
                self.send_json(body, status=HTTPStatus.INTERNAL_SERVER_ERROR)
            except Exception:
                pass

    def _advisory_request(self, payload=None):
        if not self._require_local_agent():
            return
        with STATE._lock:
            if not STATE.store or STATE.source_mode != "aws" or not STATE.scan_key:
                status = HTTPStatus.CONFLICT if payload is not None else HTTPStatus.OK
                self.send_json({"error": "Run a read-only AWS scan with local storage first.", "rows": [],
                                "scan_id": None}, status=status)
                return
            store = AdvisoryStore(STATE.store.db_path)
            workspace = digest(STATE.scan_key)
            inventory = [dict(r, scope_scan=STATE.scan_id) for r in STATE.inventory]
            if payload is not None:
                if payload.get("scan_id") != STATE.scan_id:
                    self.send_json({"error": "Inventory changed. Refresh before importing."}, status=HTTPStatus.CONFLICT)
                    return
                try:
                    result = store.import_records(workspace, inventory, payload.get("records"))
                except ValueError as exc:
                    self.send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                    return
            else:
                result = {}
            rows = assess_assets(inventory, store.latest(workspace))
            response = dict(result, rows=rows, scan_id=STATE.scan_id, scanned_at=STATE.scanned_time)
        self.send_json(response)

    def _handle_get(self):
        parsed = urlparse(self.path)
        url_path = parsed.path.rstrip("/") or "/"
        query = parse_qs(parsed.query)
        if not self._local_access_guard(url_path, query):
            return
        mode = get_runtime_mode()

        # ----------------- API ENDPOINTS -----------------
        if url_path == "/api/health":
            m2_certified = False
            if LOCAL_ENGINE_AVAILABLE and get_m2_status is not None:
                try:
                    m2_certified = bool(get_m2_status().get("certified", False))
                except Exception:
                    m2_certified = False
            self.send_json({
                "status": "healthy",
                "platform": "ARGUS cloud security remediation",
                "version": _product_version(),
                "runtime_mode": mode,
                "can_scan_local": mode == "local_agent",
                "can_run_local_llm": mode == "local_agent" and MODEL_AVAILABLE,
                "compliance_engines": [
                    "Digital Personal Data Protection (DPDP) Act 2023 (Rule 6, Rule 6a, Rule 7, Rule 8, Rule 15)",
                    "Selected CIS AWS Foundations checks (not the full benchmark)"
                ],
                "remote_model_tier_enabled": _remote_tier_enabled(),
                "data_handling": _data_handling_note(mode),
                "m1_primary_model": "argus-m1-sft",
                "m2_certified": m2_certified,
                "autonomy_status": "CERTIFIED_AUTO_APPLY" if m2_certified else "HUMAN_REVIEW_ONLY",
                "verification_gate": "OPA policy gate with graph, intent and principal checks",
                "ollama_available": MODEL_AVAILABLE,
                "airlock_available": AIRLOCK_AVAILABLE,
                "gate_available": GATE_AVAILABLE,
                "local_engine_available": LOCAL_ENGINE_AVAILABLE,
            })
            return

        if url_path == "/api/releases":
            self.send_json(get_releases_payload())
            return

        if url_path == "/api/benchmarks":
            self.send_json(get_benchmarks_payload())
            return

        if url_path == "/api/docs":
            self.send_json(get_docs_payload())
            return

        if url_path == "/api/local/status":
            if not self._require_local_agent():
                return
            status_payload = get_local_status_payload()
            if not self._token_ok(query):
                status_payload = redact_local_status_payload(status_payload)
            self.send_json(status_payload)
            return

        if url_path == "/api/local/aws-profiles":
            if not self._require_local_agent():
                return
            profiles = list_aws_cli_profiles() if LOCAL_ENGINE_AVAILABLE and list_aws_cli_profiles else []
            self.send_json({"profiles": profiles})
            return

        if url_path == "/api/local/models/discovered":
            if not self._require_local_agent():
                return
            ggufs = discover_local_ggufs() if LOCAL_ENGINE_AVAILABLE and discover_local_ggufs else []
            ollama = check_ollama_status() if LOCAL_ENGINE_AVAILABLE and check_ollama_status else {"running": False, "models": []}
            pull_st = get_pull_status() if LOCAL_ENGINE_AVAILABLE and get_pull_status else {"active": False, "status": "idle"}
            self.send_json({"ggufs": ggufs, "ollama": ollama, "pull_status": pull_st})
            return

        if url_path == "/api/local/models/pull-status":
            if not self._require_local_agent():
                return
            pull_st = get_pull_status() if LOCAL_ENGINE_AVAILABLE and get_pull_status else {"active": False, "status": "idle"}
            self.send_json(pull_st)
            return

        if url_path == "/api/local/doctor":
            if not self._require_local_agent():
                return
            self.send_json(get_doctor_payload())
            return

        if url_path == "/api/local/scanner-role":
            if not self._require_local_agent():
                return
            try:
                role_payload = get_scanner_role_payload()
            except Exception as exc:
                self.send_json({"error": f"Scanner role template unavailable: {exc}"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            self.send_json(role_payload)
            return

        if url_path == "/api/scans":
            if not self._require_local_agent():
                return
            self.send_json(get_scans_payload())
            return

        if url_path.startswith("/api/scan/") and url_path.endswith("/status"):
            if not self._require_local_agent():
                return
            scan_id = unquote(url_path[len("/api/scan/") : -len("/status")]).strip("/")
            status_payload = get_scan_status_payload(scan_id) if scan_id else None
            if status_payload is None:
                self.send_json({"error": f"Scan not found: {scan_id}", "code": "SCAN_NOT_FOUND"}, status=HTTPStatus.NOT_FOUND)
                return
            self.send_json(status_payload)
            return

        if url_path == "/api/advisories":
            self._advisory_request()
            return

        if url_path == "/api/inventory":
            if not self._require_local_agent():
                return
            self.send_json(get_inventory_payload())
            return

        if url_path == "/api/graph/marks":
            if not self._require_local_agent():
                return
            self.send_json({"marks": STATE.get_marks()})
            return

        if url_path.startswith("/api/approvals/") and url_path.endswith("/cli-fix"):
            if not self._require_local_agent():
                return
            finding_id = unquote(url_path[len("/api/approvals/") : -len("/cli-fix")]).strip("/")
            target = STATE.get_finding(finding_id)
            if not target:
                self.send_json({"error": "Finding not found"}, status=HTTPStatus.NOT_FOUND)
                return
            if aws_cli_fix is None:
                self.send_json({"error": "AWS CLI fix helper unavailable in this build"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            try:
                fix = aws_cli_fix(target) or {}
            except Exception as exc:
                self.send_json({"error": f"Could not build the AWS CLI fix: {exc}"}, status=HTTPStatus.BAD_REQUEST)
                return
            self.send_json(
                {
                    "finding_id": finding_id,
                    "commands": list(fix.get("commands") or []),
                    "notes": fix.get("notes") or "",
                    "supported": bool(fix.get("supported")),
                }
            )
            return

        if url_path.startswith("/downloads/files/"):
            rel_name = url_path[len("/downloads/files/") :]
            self._serve_release_file(rel_name, head_only=False)
            return

        if url_path == "/api/audit/export":
            if not self._require_local_agent():
                return
            if not LOCAL_ENGINE_AVAILABLE or build_audit_bundle_zip is None:
                self.send_json({"error": "Local audit exporter unavailable"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            checkpoint = STATE.audit_checkpoint()
            STATE.audit_append("audit_export", {"head_seq": checkpoint["head_seq"],
                                                "head_hash": checkpoint["head_hash"],
                                                "chain_ok": checkpoint["chain_ok"]}, actor="local-user")
            zip_bytes = build_audit_bundle_zip(
                scan_id=STATE.scan_id,
                tenant=STATE.tenant,
                findings=STATE.findings,
                compliance=STATE.compliance,
                receipts=STATE.receipts,
                audit_rows=STATE.audit_export_rows(),
                coverage=getattr(STATE, "coverage", None),
            )
            self.send_response(HTTPStatus.OK)
            self._write_cors_headers()
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", f'attachment; filename="{STATE.scan_id or 'no-scan'}-dpdp-audit.zip"')
            self.send_header("Content-Length", str(len(zip_bytes)))
            self.end_headers()
            self.wfile.write(zip_bytes)
            return

        if url_path == "/api/overview":
            budget_str = query.get("budget", ["3"])[0]
            try:
                b = int(budget_str)
            except ValueError:
                b = 3
            self.send_json(STATE.get_overview(budget=b))
            return

        if url_path == "/api/graph":
            self.send_json(STATE.graph)
            return

        if url_path == "/api/findings":
            findings = STATE.findings_snapshot()
            if _as_bool((query.get("include_verified") or ["0"])[0]):
                self.send_json({"findings": findings, "verified_findings": STATE.verified_snapshot()})
            else:
                self.send_json(findings)
            return

        if url_path.startswith("/api/findings/"):
            f_id = unquote(url_path.replace("/api/findings/", "")).strip()
            finding = STATE.get_finding(f_id)
            if finding:
                self.send_json(finding)
            else:
                self.send_json({"error": "Finding not found"}, status=HTTPStatus.NOT_FOUND)
            return

        if url_path == "/api/compliance":
            STATE.recalculate()
            self.send_json(STATE.compliance)
            return

        if url_path == "/api/interdiction":
            budget_str = query.get("budget", ["3"])[0]
            try:
                b = int(budget_str)
            except ValueError:
                b = 3
            self.send_json(_slice_interdiction_for_budget(STATE.interdiction, b))
            return

        if url_path == "/api/approval-queue":
            self.send_json(STATE.approval_queue())
            return

        if url_path == "/api/audit-log/checkpoint":
            self.send_json(STATE.audit_checkpoint())
            return

        if url_path == "/api/audit-log/verify":
            seq_raw = (query.get("seq") or [None])[0]
            hash_raw = (query.get("hash") or [None])[0]
            try:
                seq_val = int(seq_raw) if seq_raw is not None else None
            except ValueError:
                self.send_json({"error": "seq must be an integer"}, status=HTTPStatus.BAD_REQUEST)
                return
            if (seq_raw is None) != (hash_raw is None):
                self.send_json({"error": "Give both seq and hash (a checkpoint), or neither"}, status=HTTPStatus.BAD_REQUEST)
                return
            if hash_raw is not None and not re.fullmatch(r"[0-9a-f]{64}", hash_raw):
                self.send_json({"error": "hash must be 64 lowercase hex characters"}, status=HTTPStatus.BAD_REQUEST)
                return
            self.send_json(STATE.audit_verify(expect_seq=seq_val, expect_hash=hash_raw))
            return

        if url_path == "/api/audit-log":
            try:
                limit = int((query.get("limit") or ["200"])[0])
            except ValueError:
                limit = 200
            fid = (query.get("finding_id") or [None])[0]
            kind = (query.get("kind") or [None])[0]
            self.send_json({"entries": STATE.audit_list(limit, finding_id=fid, kind=kind),
                            "chain": STATE.audit_verify()})
            return

        if url_path == "/api/trust/status":
            self.send_json(trust_status_payload())
            return

        if url_path.startswith("/api/trust-records/"):
            rid = unquote(url_path[len("/api/trust-records/"):]).strip("/")
            rec = STATE.trust_records.get(rid)
            if rec:
                self.send_json(rec)
            else:
                self.send_json({"error": "Trust record not found in this session"}, status=HTTPStatus.NOT_FOUND)
            return

        if url_path == "/api/approvals":
            pending = [
                f for f in STATE.findings_snapshot()
                if f.get("auto_apply_status") in ("NEEDS_APPROVAL", "ESCALATED")
            ]
            self.send_json(pending)
            return

        if url_path == "/api/receipts":
            self.send_json(STATE.receipts)
            return

        if url_path.startswith("/api/receipts/"):
            r_id = unquote(url_path.replace("/api/receipts/", "")).strip()
            rcpt = next((r for r in STATE.receipts if r["receipt_id"] == r_id or r["finding_id"] == r_id), None)
            if rcpt:
                self.send_json(rcpt)
            else:
                self.send_json({"error": "Receipt not found"}, status=HTTPStatus.NOT_FOUND)
            return

        if url_path == "/api/architecture":
            self.send_json(get_architecture_payload())
            return

        if url_path == "/api/tenant/status":
            self.send_json(STATE.tenant)
            return

        if url_path.startswith("/api/workflows"):
            self._handle_workflow_get(url_path, query)
            return

        # ----------------- PREVIEWS / DEMO HTML -----------------
        if url_path.startswith("/previews/"):
            prev_file = (PREVIEWS_DIR / url_path.replace("/previews/", "").strip()).resolve()
            if prev_file.is_relative_to(PREVIEWS_DIR.resolve()) and prev_file.exists() and prev_file.is_file():
                content = prev_file.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)
                return

        if url_path.startswith("/api/"):
            self.send_json({"error": "Not found", "code": "NOT_FOUND", "path": url_path}, status=HTTPStatus.NOT_FOUND)
            return

        # ----------------- REACT SPA STATIC ROUTING -----------------
        rel = parsed.path.lstrip("/")
        local_path = (DIST_DIR / rel).resolve() if rel else DIST_DIR.resolve()
        serves_index = rel in ("", "index.html")
        if not local_path.is_relative_to(DIST_DIR.resolve()) or not local_path.exists() or local_path.is_dir():
            # Fallback to index.html for React Router SPA routes
            self.path = "/index.html"
            serves_index = True

        if serves_index and get_runtime_mode() == "local_agent":
            self._send_local_index()
            return

        return super().do_GET()

    def _handle_post(self):
        parsed = urlparse(self.path)
        url_path = parsed.path.rstrip("/")
        try:
            content_len = max(0, int(self.headers.get("Content-Length", 0)))
        except ValueError:
            content_len = 0
        body_limit = _MAX_LOCAL_BODY if get_runtime_mode() == "local_agent" else _MAX_SHOWCASE_BODY
        if content_len > body_limit:
            # Refuse without reading: the body is never buffered.
            self.close_connection = True
            self.send_json(
                {"error": "Request body too large", "code": "BODY_TOO_LARGE", "limit_bytes": body_limit},
                status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
            )
            return
        if (
            get_runtime_mode() == "local_agent"
            and content_len > _MAX_UNAUTHENTICATED_BODY
            and not self._token_ok(parse_qs(parsed.query))
        ):
            # Do not buffer large bodies for requests that are about to be refused.
            self.close_connection = True
            content_len = 0
        # Read the body before any early error response: closing a socket with unread
        # request data makes Windows reset the connection before the client sees the reply.
        body = self.rfile.read(content_len) if content_len > 0 else b"{}"
        if not self._local_access_guard(url_path, parse_qs(parsed.query)):
            return

        try:
            payload = json.loads(body.decode("utf-8")) if body else {}
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}

        if url_path == "/api/advisories/import":
            self._advisory_request(payload)
            return

        # 0. Phase 7: run one finding through the tiered pipeline again
        if url_path.startswith("/api/findings/") and url_path.endswith("/remediate"):
            if not self._require_local_agent():
                return
            finding_id = unquote(url_path[len("/api/findings/") : -len("/remediate")]).strip("/")
            if not STATE.get_finding(finding_id):
                self.send_json({"error": "Finding not found"}, status=HTTPStatus.NOT_FOUND)
                return
            try:
                result, err = STATE.remediate_again(finding_id)
            except Exception as exc:
                self.send_json({"error": f"Remediation failed ({type(exc).__name__}): {str(exc)[:200]}"},
                               status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            if err:
                self.send_json({"error": err}, status=HTTPStatus.CONFLICT)
                return
            self.send_json({"success": True, **result})
            return

        # 0b. Phase 7: drift breaker (a person reports how an auto-applied change went, or re-arms autonomy)
        if url_path in ("/api/trust/breaker/outcome", "/api/trust/breaker/reset"):
            if not self._require_local_agent():
                return
            if default_breaker is None:
                self.send_json({"error": "Drift breaker unavailable in this build"}, status=HTTPStatus.SERVICE_UNAVAILABLE)
                return
            breaker = default_breaker()
            if url_path.endswith("/reset"):
                by = str(payload.get("by") or "reviewer")[:60]
                state = breaker.reset(by=by)
                STATE.audit_append("breaker_reset", {"state": state}, actor=by)
            else:
                fid = str(payload.get("finding_id") or "")
                if not fid:
                    self.send_json({"error": "finding_id is required"}, status=HTTPStatus.BAD_REQUEST)
                    return
                ok, severe = _as_bool(payload.get("ok")), _as_bool(payload.get("severe"))
                note = str(payload.get("note") or "")
                state = breaker.record_outcome(ok, finding_id=fid, note=note, severe=severe)
                STATE.audit_append("breaker_outcome", {"ok": ok, "severe": severe, "note": note[:200], "state": state},
                                   finding_id=fid, actor="reviewer")
            self.send_json({"success": True, "breaker": breaker.snapshot()})
            return

        # 1. Approve a finding
        if url_path.startswith("/api/approvals/") and url_path.endswith("/approve"):
            parts = url_path.split("/")
            # format: /api/approvals/<id>/approve
            if len(parts) >= 4:
                finding_id = unquote(parts[3])
                try:
                    updated = STATE.approve_finding(finding_id, payload.get("review_digest"))
                except ValueError as exc:
                    self.send_json({"error": str(exc)}, status=HTTPStatus.CONFLICT)
                    return
                if updated:
                    self.send_json({
                        "success": True,
                        "message": (
                            f"Finding {finding_id}: approved, awaiting verification. ARGUS does not deploy changes; "
                            "apply the fix, then re-scan to confirm it."
                        ),
                        "finding": _with_lifecycle(updated),
                        "pending_count": len([
                            f for f in STATE.findings
                            if f.get("auto_apply_status") in ("NEEDS_APPROVAL", "ESCALATED")
                        ])
                    })
                    return
                else:
                    self.send_json({"error": "Finding not found"}, status=HTTPStatus.NOT_FOUND)
                    return

        # 1b. Export a unified-diff .patch for an IaC finding (local_agent only)
        if url_path.startswith("/api/approvals/") and url_path.endswith("/export-patch"):
            if not self._require_local_agent():
                return
            finding_id = unquote(url_path[len("/api/approvals/") : -len("/export-patch")]).strip("/")
            target = STATE.get_finding(finding_id)
            if not target:
                self.send_json({"error": "Finding not found"}, status=HTTPStatus.NOT_FOUND)
                return
            if export_patch_file is not None:
                try:
                    res = export_patch_file(target) or {}
                except Exception as exc:
                    self.send_json({"error": f"Patch export failed: {exc}", "finding_id": finding_id}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                    return
                if not res.get("ok"):
                    self.send_json(
                        {"error": res.get("error") or "This finding cannot be exported as a Terraform patch.", "finding_id": finding_id},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                patch_path = str(res.get("patch_path") or "")
                content = res.get("content") or ""
                applies_cleanly = bool(res.get("applies_cleanly"))
            else:
                # Builds without local_engine.remediation: legacy diff export.
                if not LOCAL_ENGINE_AVAILABLE or export_finding_patch is None:
                    self.send_json({"error": "Patch exporter unavailable"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                    return
                if not target.get("source_file"):
                    self.send_json(
                        {"error": "Patch export needs a Terraform (IaC) finding. Use the AWS CLI fix for live findings.", "finding_id": finding_id},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                legacy_path = export_finding_patch(target)
                patch_path = str(legacy_path)
                content = legacy_path.read_text(encoding="utf-8")
                applies_cleanly = False
            updated = STATE.set_remediation_status(
                finding_id,
                "PATCH_EXPORTED",
                {"patch_path": patch_path, "applies_cleanly": applies_cleanly},
            )
            STATE.audit_append("patch_exported", {"patch_file": Path(patch_path).name if patch_path else None,
                                                  "applies_cleanly": applies_cleanly},
                               finding_id=finding_id, actor="local-user")
            self.send_json({
                "success": True,
                "finding_id": finding_id,
                "patch_path": patch_path,
                "content": content,
                "applies_cleanly": applies_cleanly,
                "finding": _with_lifecycle(updated) if updated else updated,
                "message": "Patch exported. The finding stays open until a re-scan confirms the fix.",
            })
            return

        # 1c. Open a pull request with the fix in the finding's git repository (local_agent only)
        if url_path.startswith("/api/approvals/") and url_path.endswith("/open-pr"):
            if not self._require_local_agent():
                return
            finding_id = unquote(url_path[len("/api/approvals/") : -len("/open-pr")]).strip("/")
            target = STATE.get_finding(finding_id)
            if not target:
                self.send_json({"error": "Finding not found"}, status=HTTPStatus.NOT_FOUND)
                return
            reviewed_digest = payload.get("review_digest")
            if reviewed_digest is not None:
                if reviewed_digest != proposal_digest(target):
                    self.send_json(
                        {"error": "Proposal or evidence changed since review. Refresh before opening a PR."},
                        status=HTTPStatus.CONFLICT,
                    )
                    return
            if open_pull_request is None:
                self.send_json({"error": "Pull request helper unavailable in this build"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            push = _as_bool(payload.get("push", True))
            draft = _as_bool(payload.get("draft", True))
            try:
                res = _call_with_supported_kwargs(open_pull_request, target, push=push, draft=draft)[0] or {}
            except Exception as exc:
                self.send_json({"error": f"Could not open a pull request: {exc}", "finding_id": finding_id}, status=HTTPStatus.BAD_REQUEST)
                return
            if not res.get("ok"):
                self.send_json(
                    {
                        "error": res.get("error") or res.get("message") or "Could not open a pull request.",
                        "finding_id": finding_id,
                        "branch": res.get("branch"),
                        "message": res.get("message"),
                    },
                    status=HTTPStatus.BAD_REQUEST,
                )
                return
            detail = {k: res.get(k) for k in ("branch", "commit", "pushed", "pr_url", "compare_url")}
            # Without a pull request URL only a branch exists (local, or pushed with a compare link).
            pr_status = "PR_OPENED" if res.get("pr_url") else "BRANCH_CREATED"
            updated = STATE.set_remediation_status(finding_id, pr_status, detail)
            STATE.audit_append(pr_status.lower(), dict(detail), finding_id=finding_id, actor="local-user")
            self.send_json({
                "success": True,
                "branch": res.get("branch"),
                "commit": res.get("commit"),
                "pushed": bool(res.get("pushed")),
                "pr_url": res.get("pr_url"),
                "compare_url": res.get("compare_url"),
                "message": (res.get("message") or "Pull request prepared.")
                + " The finding stays open until the change is merged, deployed and confirmed by a re-scan.",
                "finding": _with_lifecycle(updated) if updated else updated,
            })
            return

        # 1d. Attack Map node marks (crown jewel / entry point overrides) (local_agent only)
        if url_path.startswith("/api/graph/nodes/") and url_path.endswith("/marks"):
            if not self._require_local_agent():
                return
            node_id = unquote(url_path[len("/api/graph/nodes/") : -len("/marks")])
            if not node_id:
                self.send_json({"error": "Missing node id"}, status=HTTPStatus.BAD_REQUEST)
                return
            current = STATE.get_marks().get(node_id, {"crown_jewel": None, "entry": None})
            new_vals: Dict[str, Optional[bool]] = {}
            for field in ("crown_jewel", "entry"):
                if field not in payload:
                    new_vals[field] = current.get(field)
                    continue
                val = payload.get(field)
                if val is not None and not isinstance(val, bool):
                    self.send_json({"error": f"{field} must be true, false or null"}, status=HTTPStatus.BAD_REQUEST)
                    return
                new_vals[field] = val
            marks = STATE.set_mark(node_id, new_vals["crown_jewel"], new_vals["entry"])
            rescan_id: Optional[str] = None
            rescan_note: Optional[str] = None
            last = STATE.load_scan_params()
            if last and STATE.has_live_scan():
                job, active = start_scan_job(
                    last["kind"], last["params"], rescan=True, rescan_of=STATE.scan_id
                )
                if job is not None:
                    rescan_id = job["scan_id"]
                else:
                    rescan_note = f"A scan is already running ({active}); the mark applies from the next scan."
            else:
                rescan_note = "Saved. The mark applies from your next scan."
            self.send_json({"marks": marks, "rescan_scan_id": rescan_id, "message": rescan_note})
            return

        # 2. Run live pipeline demo scenario
        if url_path in ("/api/pipeline/run", "/api/pipeline/reset", "/api/tenant/connect") and get_runtime_mode() == "local_agent":
            # Sample scenarios belong to the hosted preview. In the local agent they would mix fictional
            # findings into (or overwrite) a real workspace.
            self.send_json(
                {
                    "error": "Sample scenarios run only in the hosted preview. Your local workspace holds real scan data; "
                    "use New scan instead.",
                    "code": "SAMPLE_ONLY",
                },
                status=HTTPStatus.FORBIDDEN,
            )
            return

        if url_path == "/api/pipeline/run":
            scenario = payload.get("scenario", "encryption")
            result = execute_pipeline_scenario(scenario)
            self.send_json(result)
            return

        # 3. Reset pipeline state
        if url_path == "/api/pipeline/reset":
            STATE.reset()
            self.send_json({
                "success": True,
                "message": "ARGUS pipeline environment reset to initial state.",
                "overview": STATE.get_overview()
            })
            return

        # 4. Connect real startup AWS tenant
        if url_path == "/api/tenant/connect":
            updated = STATE.connect_tenant(payload)
            self.send_json({
                "success": True,
                "message": "Sample workspace relabelled for this view. The hosted preview does not connect to AWS.",
                "tenant": updated
            })
            return

        # 5. Re-run the last scan (local_agent only)
        if url_path == "/api/scan/rescan":
            if not self._require_local_agent():
                return
            last = STATE.load_scan_params()
            if not last:
                self.send_json(
                    {"error": "No previous scan to repeat. Run a scan first.", "code": "NO_PREVIOUS_SCAN"},
                    status=HTTPStatus.BAD_REQUEST,
                )
                return
            self._handle_scan_request(
                last["kind"], last["params"], async_mode=_as_bool(payload.get("async")), rescan=True
            )
            return

        # 6. Scan Terraform folder / plan.json / GitHub repo / live AWS (local_agent only)
        if url_path in ("/api/scan/terraform", "/api/scan/tfplan", "/api/scan/github", "/api/scan/aws"):
            if not self._require_local_agent():
                return
            kind = url_path.rsplit("/", 1)[-1]
            try:
                params = _normalize_scan_params(kind, payload)
            except ValueError as exc:
                self.send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            self._handle_scan_request(kind, params, async_mode=_as_bool(payload.get("async")), rescan=False)
            return

        # 7. Register local GGUF model into Ollama (local_agent only)
        if url_path == "/api/local/models/import":
            if not self._require_local_agent():
                return
            if not LOCAL_ENGINE_AVAILABLE or register_local_gguf is None:
                self.send_json({"error": "Model manager unavailable"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            gguf_path = payload.get("ggufPath") or payload.get("gguf_path", "")
            model_name = payload.get("modelName") or payload.get("model_name", "argus-m1-sft")
            base_model = payload.get("baseModel") or payload.get("base_model", "qwen3.5:4b")
            try:
                res = register_local_gguf(gguf_path, model_name=model_name, base_model=base_model)
            except (FileNotFoundError, ValueError) as exc:
                self.send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            except Exception as exc:
                self.send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            self.send_json(res)
            return

        # 8. Pull Ollama / HuggingFace model tag in background (local_agent only)
        if url_path == "/api/local/models/pull":
            if not self._require_local_agent():
                return
            if not LOCAL_ENGINE_AVAILABLE or start_pull_ollama_model is None:
                self.send_json({"error": "Model manager unavailable"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            model_ref = (payload.get("model") or payload.get("modelRef") or "").strip()
            try:
                endpoint = _loopback_endpoint(payload.get("endpoint"))
                res = start_pull_ollama_model(model_ref, endpoint=endpoint)
            except ValueError as exc:
                self.send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            except RuntimeError as exc:
                self.send_json({"error": str(exc)}, status=HTTPStatus.SERVICE_UNAVAILABLE)
                return
            except Exception as exc:
                self.send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            self.send_json(res, status=HTTPStatus.ACCEPTED)
            return

        # 8b. Start local Ollama service if installed (local_agent only)
        if url_path == "/api/local/ollama/start":
            if not self._require_local_agent():
                return
            if not LOCAL_ENGINE_AVAILABLE or ensure_ollama_running is None:
                self.send_json({"error": "Ollama manager unavailable"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            try:
                endpoint = _loopback_endpoint(payload.get("endpoint"))
            except ValueError as exc:
                self.send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            try:
                st = ensure_ollama_running(endpoint=endpoint, start_timeout=8.0)
            except Exception as exc:
                self.send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            if not st.get("running"):
                self.send_json(
                    {"error": st.get("error") or "Ollama service is not running.", "ollama": st},
                    status=HTTPStatus.SERVICE_UNAVAILABLE,
                )
                return
            self.send_json({"success": True, "ollama": st})
            return

        # 9. Native Windows Folder / GGUF File Picker (local_agent only)
        if url_path in ("/api/local/dialog/folder", "/api/local/dialog/file"):
            if not self._require_local_agent():
                return
            if not LOCAL_ENGINE_AVAILABLE or pick_local_path is None:
                self.send_json({"error": "Native file dialog helper unavailable"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            mode = "folder" if url_path.endswith("/folder") else "gguf"
            initial_dir = payload.get("initialDir") or payload.get("initial_dir") or None
            try:
                selected = pick_local_path(mode=mode, initial_dir=initial_dir)
            except Exception as exc:
                self.send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            self.send_json({"selected": selected, "cancelled": selected is None})
            return

        if url_path.startswith("/api/workflows"):
            self._handle_workflow_post(url_path, payload)
            return

        self.send_json({"error": "Not Found"}, status=HTTPStatus.NOT_FOUND)

    def _simulated_showcase_workflow_runs(self) -> List[Dict[str, Any]]:
        """Clearly labeled fictional showcase workflow scenario (no customer data, models, or git writes)."""
        return [
            {
                "run_id": "wfr-showcase-payroll-001",
                "workspace_id": "showcase",
                "scan_id": STATE.scan_id,
                "source_revision": "showcase-fictional-rev1",
                "finding_id": "F-b42cc0f7",
                "rule_id": "dpdp.rule6_public_exposure",
                "resource_id": "BUCKET_1",
                "resource_name": "swasthya-citizen-health-records",
                "resource_address": "aws_s3_bucket.medical_records",
                "template_id": "s3-pab-remediation",
                "template_version": 1,
                "status": "ready_for_review",
                "revision": 3,
                "is_simulated": True,
                "execution_profile": "simulated",
                "created_at": "2026-12-11T09:00:00Z",
                "updated_at": "2026-12-11T09:01:00Z",
                "investigation": {
                    "worker": "investigation",
                    "status": "completed",
                    "observations": [
                        {
                            "id": "obs-sim-1",
                            "kind": "config_evidence",
                            "citation": "showcase:medical_records",
                            "detail": "Fictional sample bucket has Public Access Block flags set to false.",
                        }
                    ],
                    "model_relationships": [
                        {
                            "source_label": "prod-read-role",
                            "etype": "CAN_ACCESS",
                            "target_id": "arn:aws:s3:::customer-data",
                            "evidence_kind": "modeled",
                        }
                    ],
                    "unknowns": ["Showcase scenario is fictional and read-only; no repository or AWS account is connected."],
                },
                "source_ownership": {
                    "worker": "source_ownership",
                    "status": "completed",
                    "authority_status": "resolved",
                    "environment": "showcase",
                    "accountable_owner": "fictional-data-owner@example.invalid",
                    "code_reviewers": ["@fictional-platform"],
                    "codeowners_authority": "code_reviewer_only",
                    "intended_access": "private",
                    "approved_service_readers": ["prod-read-role"],
                },
                "owner_decision": {
                    "decision": "confirmed",
                    "actor": "fictional-data-owner@example.invalid",
                    "role": "data_owner",
                    "intended_access": "private",
                    "principal": "prod-read-role",
                    "environment": "showcase",
                    "decided_at": "2026-12-11T09:00:30Z",
                },
                "obligations": [
                    {"id": "deny_public_access", "status": "pass", "basis": "modeled", "description": "Block public ACLs and policies (fictional preview)."},
                    {"id": "preserve_approved_read", "status": "pass", "basis": "modeled", "principal": "prod-read-role", "description": "Preserve IAM reader prod-read-role (fictional preview)."},
                    {"id": "deployment_continuity", "status": "pending", "basis": "live_required", "description": "Deployment verification is disabled in the public showcase."},
                ],
                "candidate": {
                    "abstained": False,
                    "tier_used": "T0",
                    "generator_model": "showcase_preview",
                },
                "verification": {
                    "passed": True,
                    "eligible_for_pr": False,
                    "outcome": "pass",
                    "checks": {"showcase_preview": True},
                    "reasons": ["Public showcase is read-only; connect a local engine to publish a real draft PR."],
                },
                "diff_artifact": {
                    "diff_text": INITIAL_FINDINGS[0]["diff"]["after"],
                    "diff_hash": "showcase-fictional-diff",
                    "tracked_files": ["showcase/medical_records.tf"],
                    "base_branch": "main",
                    "base_sha": "showcase-fictional-rev1",
                },
                "agent_trace": [
                    {
                        "step_id": "coord_scope",
                        "agent": "Coordinator",
                        "title": "[Simulated] Pin showcase revision & spawn read-only workers",
                        "status": "completed",
                        "thought": "Simulated AWS Free Tier preview run for fictional medical_records bucket.",
                        "observation": "Preview only; no local repo or GitHub token used.",
                        "tool": "showcase_preview",
                        "started_at": "2026-12-11T09:00:00Z",
                        "updated_at": "2026-12-11T09:00:05Z",
                    },
                    {
                        "step_id": "investigation",
                        "agent": "Investigation Worker",
                        "title": "[Simulated] Inspect graph edges & IAM readers",
                        "status": "completed",
                        "thought": "Modeled IAM reader prod-read-role accessing fictional bucket arn:aws:s3:::customer-data.",
                        "observation": "Intended access is private; public access block missing.",
                        "tool": "showcase_preview",
                        "started_at": "2026-12-11T09:00:05Z",
                        "updated_at": "2026-12-11T09:00:15Z",
                    },
                    {
                        "step_id": "repair_draft",
                        "agent": "Repair Drafter",
                        "title": "[Simulated] Synthesize Patch-IR preview",
                        "status": "completed",
                        "thought": "Prepared deterministic S3 Public Access Block template diff.",
                        "observation": "Write actions remain disabled in public showcase mode.",
                        "tool": "showcase_preview",
                        "started_at": "2026-12-11T09:00:35Z",
                        "updated_at": "2026-12-11T09:01:00Z",
                    },
                ],
                "timeline": [
                    {"at": "2026-12-11T09:00:00Z", "revision": 1, "event": "run_created", "detail": "Fictional showcase workflow preview."},
                    {"at": "2026-12-11T09:00:30Z", "revision": 2, "event": "owner_decision_recorded", "detail": "Fictional owner confirmed private access."},
                    {"at": "2026-12-11T09:01:00Z", "revision": 3, "event": "verification_completed", "detail": "Fictional preview ready; writes disabled in showcase mode."},
                ],
                "tasks": [],
                "effects": [],
                "evidence_refs": [],
            }
        ]

    def _workflow_idempotency_key(self, payload: Dict[str, Any]) -> Optional[str]:
        hdr = (self.headers.get("Idempotency-Key") or "").strip()
        if hdr:
            return hdr[:128]
        val = payload.get("idempotency_key")
        return str(val).strip()[:128] if val else None

    def _handle_workflow_get(self, url_path: str, query: Dict[str, List[str]]) -> None:
        if get_runtime_mode() != "local_agent":
            sim_runs = self._simulated_showcase_workflow_runs()
            if url_path == "/api/workflows/templates":
                from local_engine.workflow_store import DEFAULT_TEMPLATE_V1

                self.send_json({"templates": [{"template_id": "s3-pab-remediation", "version": 1, "definition": DEFAULT_TEMPLATE_V1, "status": "published"}], "is_simulated": True})
                return
            if url_path == "/api/workflows/runs":
                self.send_json({"runs": sim_runs, "workspace_id": "showcase", "is_simulated": True})
                return
            if url_path.startswith("/api/workflows/runs/"):
                run_id = unquote(url_path[len("/api/workflows/runs/") :]).strip("/")
                hit = next((r for r in sim_runs if r["run_id"] == run_id), None)
                if hit:
                    self.send_json(hit)
                else:
                    self.send_json({"error": "Simulated workflow run not found"}, status=HTTPStatus.NOT_FOUND)
                return
            self.send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return

        coord = STATE.workflow_coordinator()
        if coord is None:
            self.send_json({"error": "Workflow engine unavailable"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        ws_id = STATE.current_workspace_id()
        requested_ws = (query.get("workspace_id") or [None])[0]
        if requested_ws and requested_ws != ws_id:
            self.send_json({"error": "Workspace access denied", "code": "WORKSPACE_FORBIDDEN"}, status=HTTPStatus.FORBIDDEN)
            return

        if url_path == "/api/workflows/templates":
            self.send_json({"templates": coord.store.list_templates(), "workspace_id": ws_id})
            return

        if url_path == "/api/workflows/runs":
            status_f = (query.get("status") or [None])[0]
            finding_f = (query.get("finding_id") or [None])[0]
            runs = coord.store.list_runs(workspace_id=ws_id, status=status_f, finding_id=finding_f)
            from local_engine.agent_llm import reasoning_model
            from local_engine.ollama_manager import cached_ollama_status

            ollama_policy_enabled = os.environ.get("ARGUS_OLLAMA_ENABLED", "1").strip() != "0"
            models = cached_ollama_status() if ollama_policy_enabled else {}
            reasoner = reasoning_model(models)
            self.send_json({
                "runs": runs,
                "workspace_id": ws_id,
                "is_simulated": False,
                "ollama_policy_enabled": ollama_policy_enabled,
                "workflow_reasoning_model": reasoner,
                "workflow_hybrid_ready": bool(reasoner or (
                    models.get("running") and any(
                        name in ("argus-m1-sft", "argus-m1-sft:latest") for name in models.get("models", [])
                    )
                )),
            })
            return

        if url_path.startswith("/api/workflows/runs/"):
            rest = url_path[len("/api/workflows/runs/") :].strip("/")
            parts = rest.split("/")
            run_id = unquote(parts[0])
            try:
                if len(parts) == 2 and parts[1] == "github-base":
                    run = coord.store.get_run(run_id, workspace_id=ws_id)
                    self.send_json(coord.github_base_status(run, api_base=os.environ.get("ARGUS_GITHUB_API_URL")))
                    return
                if len(parts) == 3 and parts[1] == "evidence":
                    ev_id = unquote(parts[2])
                    ev = coord.store.get_evidence(run_id, ev_id, workspace_id=ws_id)
                    self.send_json(ev)
                    return
                if len(parts) == 1:
                    run = coord.store.get_run(run_id, workspace_id=ws_id)
                    self.send_json(run)
                    return
            except WorkspaceAccessError as exc:
                self.send_json({"error": str(exc), "code": "WORKSPACE_FORBIDDEN"}, status=HTTPStatus.FORBIDDEN)
                return
            except WorkflowNotFoundError as exc:
                self.send_json({"error": str(exc), "code": "NOT_FOUND"}, status=HTTPStatus.NOT_FOUND)
                return
            except WorkflowConflictError as exc:
                self.send_json({"error": str(exc), "code": "CONFLICT"}, status=HTTPStatus.CONFLICT)
                return

        self.send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    def _handle_workflow_post(self, url_path: str, payload: Dict[str, Any]) -> None:
        if not self._require_local_agent():
            return
        coord = STATE.workflow_coordinator()
        if coord is None:
            self.send_json({"error": "Workflow engine unavailable"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        ws_id = STATE.current_workspace_id()
        requested_ws = payload.get("workspace_id")
        if requested_ws and requested_ws != ws_id:
            self.send_json({"error": "Workspace access denied", "code": "WORKSPACE_FORBIDDEN"}, status=HTTPStatus.FORBIDDEN)
            return
        idem_key = self._workflow_idempotency_key(payload)

        if url_path == "/api/workflows/templates/publish":
            tid = str(payload.get("template_id") or "s3-pab-remediation")
            defn = payload.get("definition")
            if not isinstance(defn, dict):
                self.send_json({"error": "definition object is required"}, status=HTTPStatus.BAD_REQUEST)
                return
            try:
                tpl = coord.store.publish_template_version(tid, defn)
            except ValueError as exc:
                self.send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            self.send_json({"success": True, "template": tpl}, status=HTTPStatus.CREATED)
            return

        if url_path == "/api/workflows/runs":
            finding_id = str(payload.get("finding_id") or "").strip()
            if not finding_id:
                self.send_json({"error": "finding_id is required"}, status=HTTPStatus.BAD_REQUEST)
                return
            if not STATE.has_live_scan():
                self.send_json({"error": "Run a scan before starting a remediation workflow."}, status=HTTPStatus.CONFLICT)
                return
            finding = STATE.get_finding(finding_id)
            if not finding:
                self.send_json({"error": f"Finding {finding_id!r} not found in current scan."}, status=HTTPStatus.NOT_FOUND)
                return
            raw_ctx = (STATE.remediation_ctx or {}).get("raw_findings") or {}
            raw = raw_ctx.get(finding_id) or {}
            merged_finding = dict(raw)
            merged_finding.update(finding)
            if raw.get("attributes"):
                merged_finding["attributes"] = dict(raw["attributes"])
            profile = str(payload.get("execution_profile") or "rules_only").strip()
            advisory_rows = None
            if STATE.source_mode == "aws" and isinstance(STATE.store, LocalStateStore):
                try:
                    adv_store = AdvisoryStore(STATE.store.db_path)
                    advisory_rows = assess_assets(STATE.inventory, adv_store.latest(ws_id))
                except Exception:
                    advisory_rows = None
            async_mode = _as_bool(payload.get("async_mode", False))
            step_delay = float(payload.get("step_delay_sec") or (0.30 if async_mode else 0.0))
            try:
                run, created = coord.start_run(
                    workspace_id=ws_id,
                    finding=merged_finding,
                    scan_id=STATE.scan_id,
                    source_revision=(STATE.repo_meta or {}).get("commit_full") or (STATE.repo_meta or {}).get("commit") or STATE.scan_id,
                    graph=STATE.graph,
                    inventory=STATE.inventory,
                    coverage=STATE.coverage,
                    repo_meta=STATE.repo_meta,
                    execution_profile=profile,
                    idempotency_key=idem_key,
                    advisory_rows=advisory_rows,
                    async_mode=async_mode,
                    step_delay_sec=step_delay,
                )
            except WorkflowConflictError as exc:
                self.send_json({"error": str(exc), "code": "CONFLICT"}, status=HTTPStatus.CONFLICT)
                return
            STATE.audit_append("workflow_run_started", {"run_id": run["run_id"], "template_version": run["template_version"], "created": created}, finding_id=finding_id, actor="operator")
            self.send_json({"success": True, "created": created, "run": run}, status=HTTPStatus.CREATED if created else HTTPStatus.OK)
            return

        if not url_path.startswith("/api/workflows/runs/"):
            self.send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return

        rest = url_path[len("/api/workflows/runs/") :].strip("/")
        parts = rest.split("/")
        if len(parts) != 2:
            self.send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return
        run_id, action = unquote(parts[0]), parts[1]

        try:
            current_run = coord.store.get_run(run_id, workspace_id=ws_id)
        except WorkspaceAccessError as exc:
            self.send_json({"error": str(exc), "code": "WORKSPACE_FORBIDDEN"}, status=HTTPStatus.FORBIDDEN)
            return
        except WorkflowNotFoundError as exc:
            self.send_json({"error": str(exc), "code": "NOT_FOUND"}, status=HTTPStatus.NOT_FOUND)
            return

        try:
            cached = coord.store.check_idempotency(run_id, action, idem_key, payload)
            if cached is not None:
                code, resp = cached
                self.send_json(resp, status=code)
                return
        except WorkflowConflictError as exc:
            self.send_json({"error": str(exc), "code": "IDEMPOTENCY_MISMATCH"}, status=HTTPStatus.CONFLICT)
            return

        raw_expected_rev = payload.get("expected_revision")
        if raw_expected_rev is None:
            if action == "sync-pr":
                expected_rev = int(current_run["revision"])
            else:
                self.send_json(
                    {"error": "expected_revision integer is required for state-changing workflow requests.", "code": "BAD_REQUEST"},
                    status=HTTPStatus.BAD_REQUEST,
                )
                return
        elif isinstance(raw_expected_rev, bool):
            self.send_json(
                {"error": "expected_revision integer is required for state-changing workflow requests.", "code": "BAD_REQUEST"},
                status=HTTPStatus.BAD_REQUEST,
            )
            return
        else:
            try:
                expected_rev = int(raw_expected_rev)
            except (TypeError, ValueError):
                self.send_json(
                    {"error": "expected_revision must be an integer.", "code": "BAD_REQUEST"},
                    status=HTTPStatus.BAD_REQUEST,
                )
                return

        pr_sync_info: Optional[Dict[str, Any]] = None
        try:
            if action == "owner-decision":
                async_mode = _as_bool(payload.get("async_mode", False))
                step_delay = float(payload.get("step_delay_sec") or (0.30 if async_mode else 0.0))
                run = coord.submit_owner_decision(
                    run_id=run_id,
                    workspace_id=ws_id,
                    expected_revision=expected_rev,
                    decision=str(payload.get("decision") or ""),
                    actor=str(payload.get("actor") or ""),
                    role=str(payload.get("role") or "data_owner"),
                    intended_access=payload.get("intended_access"),
                    principal=payload.get("principal"),
                    environment=payload.get("environment"),
                    expiry_days=int(payload.get("expiry_days") or 30),
                    rationale=str(payload.get("rationale") or ""),
                    repair_input=payload.get("repair_input", ""),
                    execution_profile=payload.get("execution_profile"),
                    graph_ctx=(STATE.remediation_ctx or {}).get("graph_ctx"),
                    async_mode=async_mode,
                    step_delay_sec=step_delay,
                )
            elif action == "review-approve":
                run = coord.approve_review(
                    run_id=run_id,
                    workspace_id=ws_id,
                    expected_revision=expected_rev,
                    reviewer=str(payload.get("reviewer") or "security-reviewer"),
                    reviewer_role=str(payload.get("reviewer_role") or "security_reviewer"),
                    diff_hash=str(payload.get("diff_hash") or ""),
                    proposal_digest_val=str(payload.get("proposal_digest") or ""),
                    destination_repo=payload.get("destination_repo"),
                )
                STATE.mark_workflow_approved(run["finding_id"], run.get("review_approval"))
            elif action == "publish":
                run = coord.publish_draft(
                    run_id=run_id,
                    workspace_id=ws_id,
                    expected_revision=expected_rev,
                    reviewer=str(payload.get("reviewer") or "security-reviewer"),
                    reviewer_role=str(payload.get("reviewer_role") or "security_reviewer"),
                    publish_mode=str(payload.get("publish_mode") or "draft_pr"),
                    allowlisted_repo=payload.get("allowlisted_repo"),
                    api_base=os.environ.get("ARGUS_GITHUB_API_URL"),
                    revoked_reviewers=set(payload.get("revoked_reviewers") or []),
                )
                pub = run.get("publication") or {}
                rem_st = "PR_OPENED" if pub.get("pr_url") else ("BRANCH_CREATED" if pub.get("branch") else "PATCH_EXPORTED")
                STATE.mark_workflow_approved(run["finding_id"], run.get("review_approval"))
                STATE.set_remediation_status(run["finding_id"], rem_st, pub)
                STATE.audit_append(f"workflow_{rem_st.lower()}", {"run_id": run_id, "branch": pub.get("branch"), "pr_url": pub.get("pr_url"), "commit_sha": pub.get("commit_sha")}, finding_id=run["finding_id"], actor=str(payload.get("reviewer") or "security-reviewer"))
            elif action == "verify-source":
                run = coord.verify_source_commit(
                    run_id=run_id,
                    workspace_id=ws_id,
                    expected_revision=expected_rev,
                    repo_source=payload.get("repo_source"),
                    subpath=payload.get("subpath") or (STATE.repo_meta or {}).get("subpath"),
                )
                STATE.audit_append("workflow_source_verified", {"run_id": run_id, "source_verified": (run.get("closure") or {}).get("source_verified")}, finding_id=run["finding_id"], actor="argus-verifier")
            elif action == "sync-pr":
                run, pr_sync_info = coord.sync_pr_status(
                    run_id=run_id,
                    workspace_id=ws_id,
                    api_base=os.environ.get("ARGUS_GITHUB_API_URL"),
                    repo_source=payload.get("repo_source"),
                    subpath=payload.get("subpath") or (STATE.repo_meta or {}).get("subpath"),
                )
                closure = run.get("closure") or {}
                pub = run.get("publication") or {}
                if closure.get("pr_merged") and closure.get("source_verified"):
                    ev_msg = (
                        f"PR #{pub.get('pr_number')} merged onto {pub.get('base_branch') or 'main'} "
                        f"and post-merge clean checkout confirmed finding removed."
                    )
                    STATE.resolve_workflow_finding(
                        run["finding_id"],
                        run=run,
                        verification_evidence=ev_msg,
                        verification_basis="pr_merged_source_verified",
                        actor=str(pub.get("merged_by") or "argus-verifier"),
                    )
                    STATE.audit_append(
                        "workflow_pr_merged_verified",
                        {"run_id": run_id, "pr_number": pub.get("pr_number"), "merge_commit_sha": pub.get("merge_commit_sha")},
                        finding_id=run["finding_id"],
                        actor="argus-verifier",
                    )
            elif action == "verify-deployment":
                run = coord.verify_deployment(
                    run_id=run_id,
                    workspace_id=ws_id,
                    expected_revision=expected_rev,
                    deployed_commit=payload.get("deployed_commit"),
                    provider_read=payload.get("provider_read"),
                    simulated=_as_bool(payload.get("simulated", False)),
                    actor=str(payload.get("actor") or "operator"),
                )
                closure = run.get("closure") or {}
                if closure.get("deployment_verified"):
                    sim_flag = bool((closure.get("deployment_receipt") or {}).get("simulated"))
                    ev_msg = (
                        "Simulated deployment verification replay recorded."
                        if sim_flag
                        else "Authorized live AWS GetPublicAccessBlock confirmed all 4 flags enabled."
                    )
                    STATE.resolve_workflow_finding(
                        run["finding_id"],
                        run=run,
                        verification_evidence=ev_msg,
                        verification_basis="simulated_deployment_replay" if sim_flag else "live_deployment_verified",
                        actor=str(payload.get("actor") or "operator"),
                    )
            elif action == "cancel":
                run = coord.cancel_run(
                    run_id=run_id,
                    workspace_id=ws_id,
                    expected_revision=expected_rev,
                    actor=str(payload.get("actor") or "operator"),
                    reason=str(payload.get("reason") or "Cancelled by operator"),
                )
            else:
                self.send_json({"error": f"Unknown workflow action {action!r}"}, status=HTTPStatus.NOT_FOUND)
                return
        except WorkspaceAccessError as exc:
            self.send_json({"error": str(exc), "code": "WORKSPACE_FORBIDDEN"}, status=HTTPStatus.FORBIDDEN)
            return
        except WorkflowNotFoundError as exc:
            self.send_json({"error": str(exc), "code": "NOT_FOUND"}, status=HTTPStatus.NOT_FOUND)
            return
        except PermissionError as exc:
            self.send_json({"error": str(exc), "code": "FORBIDDEN"}, status=HTTPStatus.FORBIDDEN)
            return
        except WorkflowConflictError as exc:
            self.send_json({"error": str(exc), "code": "CONFLICT"}, status=HTTPStatus.CONFLICT)
            return
        except ValueError as exc:
            self.send_json({"error": str(exc), "code": "BAD_REQUEST"}, status=HTTPStatus.BAD_REQUEST)
            return

        resp_body: Dict[str, Any] = {"success": True, "run": run}
        if pr_sync_info is not None:
            resp_body["pr_status"] = pr_sync_info
        coord.store.save_idempotency(run_id, action, idem_key, payload, HTTPStatus.OK, resp_body)
        self.send_json(resp_body)


def run_server(host: Optional[str] = None, port: int = 8000):
    mode = get_runtime_mode()
    bind_host = host or ("127.0.0.1" if mode == "local_agent" else "0.0.0.0")
    server = ThreadingHTTPServer((bind_host, port), ArgusAppHandler)
    print("\n" + "=" * 80)
    print("  ARGUS :: cloud security findings, fix plans and reviewed patches")
    print(f"  Runtime Mode: {mode} | Checks: DPDP Act 2023 technical controls, selected CIS AWS checks")
    print("=" * 80)
    print(f"  • Listening on:        http://{bind_host}:{port}", flush=True)
    print(f"  • Main Dashboard:      http://localhost:{port}/")
    print(f"  • Pipeline Walkthrough: http://localhost:{port}/pipeline")
    print(f"  • Attack Graph Map:    http://localhost:{port}/map")
    print(f"  • Interdiction Plan:   http://localhost:{port}/plan")
    print(f"  • Approvals & Diff:    http://localhost:{port}/approvals")
    print(f"  • DPDP Compliance:     http://localhost:{port}/compliance")
    print(f"  • Privacy Receipts:    http://localhost:{port}/proof")
    print(f"  • Empirical Results:   http://localhost:{port}/results")
    print(f"  • Documentation Hub:   http://localhost:{port}/docs")
    print(f"  • Releases & .exe:     http://localhost:{port}/downloads")
    print(f"  • Live Health API:     http://localhost:{port}/api/health")
    print("=" * 80 + "\n")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping ARGUS server.")
        server.server_close()


if __name__ == "__main__":
    p = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    run_server(port=p)
