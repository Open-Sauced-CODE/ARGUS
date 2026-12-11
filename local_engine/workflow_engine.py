"""Bounded multi-agent remediation workflow coordinator, workers, and independent verifier."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from local_engine.github_pr import (
    fetch_pr_status,
    inspect_repo_revision,
    prepare_isolated_commit,
    push_and_open_draft_pr,
    read_publish_base,
    resolve_base_commit,
    strip_patch_header,
    verify_pr_branch_source_rescan,
)
from local_engine.ollama_manager import check_ollama_status
from local_engine.paths import find_opa_binary, get_policy_dir, get_vault_paths
from local_engine.remediation import (
    S3_PUBLIC_RULES,
    build_unified_patch,
    find_git_root,
    git_apply_check,
    github_repo_from_remote,
)
from local_engine.review import digest, finding_identity, proposal_digest
from local_engine.workflow_retrieval import RetrievalRegistry
from local_engine.workflow_store import (
    WorkflowConflictError,
    WorkflowNotFoundError,
    WorkflowStore,
    WorkspaceAccessError,
)
from local_engine import agent_llm, s3_contract, workflow_repairs

SUPPORTED_WORKFLOW_RULES = frozenset({"cis.s3_public_access_block", "dpdp.rule6_public_exposure"})
APPROVED_OLLAMA_MODEL = "argus-m1-sft"
PROMPT_VERSION = "phase5-step14-v1"
TOOL_VERSION = "patch-ir-v1"
PROJECTION_POLICY = "rego-declared-default-deny-v1"
ALLOWED_REVIEW_ROLES = frozenset({"security_reviewer", "security_lead", "admin"})


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _parse_codeowners(repo_root: Optional[Path], rel_file: Optional[str]) -> List[str]:
    if not repo_root or not rel_file:
        return []
    for candidate in (
        repo_root / ".github" / "CODEOWNERS",
        repo_root / "CODEOWNERS",
        repo_root / "docs" / "CODEOWNERS",
    ):
        if not candidate.is_file():
            continue
        matched: List[str] = []
        rel_norm = "/" + rel_file.replace("\\", "/").lstrip("/")
        for line in candidate.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            parts = stripped.split()
            if len(parts) < 2:
                continue
            pat, owners = parts[0], parts[1:]
            pat_norm = pat if pat.startswith("/") else "/" + pat
            if pat == "*" or rel_norm.startswith(pat_norm.rstrip("*")) or pat_norm.rstrip("/") == rel_norm:
                matched = owners
        if matched:
            return matched
    return []


def _load_ownership_manifest(repo_root: Optional[Path], src_path: Optional[Path] = None) -> Dict[str, Any]:
    search_dirs: List[Path] = []
    if src_path:
        cur = src_path.parent if src_path.is_file() else src_path
        stop = repo_root.resolve() if repo_root else None
        for _ in range(12):
            search_dirs.append(cur)
            if stop and cur.resolve() == stop:
                break
            if cur.parent == cur:
                break
            cur = cur.parent
    if repo_root and repo_root not in search_dirs:
        search_dirs.append(repo_root)
    for d in search_dirs:
        for rel in (
            ".argus/ownership.json",
            "argus-ownership.json",
            "ownership.json",
        ):
            p = d / rel
            if p.is_file():
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        return data
                except Exception:
                    continue
    return {}


def _detect_duplicate_resources(
    inventory: List[Dict[str, Any]],
    finding: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Find other inventory entries with the same bucket name or local Terraform resource label."""
    target_name = str(finding.get("resource_name") or "")
    target_addr = str(finding.get("resource_address") or "")
    target_file = str(finding.get("source_file") or "")
    target_label = target_addr.split(".")[-1] if "." in target_addr else ""
    matches: List[Dict[str, Any]] = []
    for row in inventory or []:
        if row.get("type") != "aws_s3_bucket":
            continue
        r_name = str(row.get("name") or "")
        r_addr = str(row.get("address") or "")
        r_file = str(row.get("source_file") or "")
        if r_file == target_file and r_addr == target_addr:
            continue
        if (target_name and r_name == target_name) or (target_label and r_addr.endswith(f".{target_label}")):
            matches.append(
                {
                    "name": r_name,
                    "address": r_addr,
                    "source_file": r_file,
                    "region": row.get("region"),
                    "tags": row.get("tags") or {},
                }
            )
    return matches


def _infer_env_from_path(source_file: Optional[str], tags: Dict[str, Any]) -> Optional[str]:
    for key in ("Environment", "environment", "Env", "env"):
        if tags.get(key):
            return str(tags[key])
    if source_file:
        norm = source_file.replace("\\", "/")
        m = re.search(r"/envs?/([^/]+)/", norm, re.IGNORECASE)
        if m:
            return m.group(1)
    return None


def _get_ollama_model_digest(model_name: str, ollama_status: Optional[Dict[str, Any]] = None) -> Optional[str]:
    import urllib.request

    host = (ollama_status or {}).get("endpoint") or "http://127.0.0.1:11434"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"{host.rstrip('/')}/api/tags", timeout=2.0) as resp:
            tags = json.loads(resp.read().decode("utf-8"))
        for m in tags.get("models") or []:
            name = str(m.get("name") or "")
            if name == model_name or name == f"{model_name}:latest" or name.split(":")[0] == model_name:
                return str(m.get("digest") or "") or None
    except Exception:
        return None
    return None


# -----------------------------------------------------------------------------
# Bounded Workers
# -----------------------------------------------------------------------------

def run_investigation_worker(
    *,
    finding: Dict[str, Any],
    graph: Dict[str, Any],
    inventory: List[Dict[str, Any]],
    source_revision: Optional[str],
    coverage: Optional[Dict[str, Any]] = None,
    advisory_rows: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Read-only worker: collects cited observations, modeled graph edges, interpretations, and unknowns."""
    res_name = str(finding.get("resource_name") or finding.get("resource_id") or "")
    canonical_id = str(finding.get("canonical_resource_id") or f"arn:aws:s3:::{res_name}")
    attrs = dict(finding.get("attributes") or {})
    hcl_before = str(finding.get("hcl_before") or "")
    source_file = finding.get("source_file")

    nodes = {n["id"]: n for n in (graph.get("nodes") or []) if isinstance(n, dict) and n.get("id")}
    edges = [e for e in (graph.get("edges") or []) if isinstance(e, dict)]

    # Locate bucket node in graph (by canonical ARN, label, or address)
    bucket_node_id = None
    for nid, n in nodes.items():
        if nid == canonical_id or (n.get("kind") == "bucket" and n.get("label") == res_name):
            bucket_node_id = nid
            break

    modeled_relationships: List[Dict[str, Any]] = []
    reader_principals: List[Dict[str, Any]] = []
    if bucket_node_id:
        incoming = [e for e in edges if e.get("target") == bucket_node_id]
        for e in incoming:
            src_id = str(e.get("source") or "")
            src_node = nodes.get(src_id) or {}
            # Walk 2 hops back to find role/user holding policy/statement
            upstream = [pe for pe in edges if pe.get("target") == src_id]
            via_roles: List[str] = []
            for pe in upstream:
                pn = nodes.get(pe.get("source") or "") or {}
                if pn.get("kind") in ("role", "user"):
                    via_roles.append(str(pn.get("label") or pn.get("id")))
                for ppe in [x for x in edges if x.get("target") == pe.get("source")]:
                    ppn = nodes.get(ppe.get("source") or "") or {}
                    if ppn.get("kind") in ("role", "user"):
                        via_roles.append(str(ppn.get("label") or ppn.get("id")))

            rel = {
                "source_id": src_id,
                "source_label": src_node.get("label") or src_id,
                "source_kind": src_node.get("kind") or "unknown",
                "etype": e.get("etype") or "EDGE",
                "target_id": bucket_node_id,
                "evidence_kind": "modeled",
                "is_attack_path": bool(e.get("isAttackPath")),
                "via_principals": sorted(set(via_roles)),
                "access_scope": e.get("access_scope") or "unspecified",
            }
            modeled_relationships.append(rel)
            if e.get("etype") == "CAN_ACCESS" and e.get("access_scope") != "broad_or_other":
                for rlabel in via_roles:
                    reader_principals.append(
                        {
                            "principal": rlabel,
                            "access_type": "iam_policy_statement",
                            "statement_id": src_id,
                            "evidence_kind": "modeled",
                        }
                    )

    inv_row = next(
        (
            r
            for r in (inventory or [])
            if (finding.get("resource_address") and r.get("address") == finding.get("resource_address"))
            or (r.get("name") == res_name and r.get("type") == "aws_s3_bucket")
        ),
        None,
    )
    tags = dict((inv_row or {}).get("tags") or {})

    observations: List[Dict[str, Any]] = [
        {
            "id": "obs-config-pab",
            "kind": "config_evidence",
            "source_revision": source_revision,
            "citation": f"{Path(source_file).name if source_file else 'scan'}:{finding.get('resource_address') or res_name}",
            "detail": (
                f"Public access flags from scan: "
                f"block_public_acls={attrs.get('block_public_acls')}, "
                f"block_public_policy={attrs.get('block_public_policy')}, "
                f"ignore_public_acls={attrs.get('ignore_public_acls')}, "
                f"restrict_public_buckets={attrs.get('restrict_public_buckets')}."
            ),
        }
    ]
    if modeled_relationships:
        observations.append(
            {
                "id": "obs-graph-edges",
                "kind": "modeled_edge",
                "source_revision": source_revision,
                "citation": f"graph:{bucket_node_id}",
                "detail": (
                    f"{len(modeled_relationships)} modeled graph edge(s) reach {res_name}; "
                    f"IAM service reader(s): {', '.join(r['principal'] for r in reader_principals) or 'none'}."
                ),
            }
        )

    # Check HCL / tags for cross-account policies, dynamic blocks, or public intent
    cross_account_detected = False
    unsupported_condition = False
    has_public_policy_or_acl = "aws_s3_bucket_policy" in hcl_before or "aws_s3_bucket_acl" in hcl_before
    if "aws_s3_bucket_policy" in hcl_before:
        if re.search(r"Condition|aws:PrincipalOrgID|aws:SourceArn|:\d{12}:", hcl_before):
            unsupported_condition = True
        if re.search(r'"\*"|:\d{12}:', hcl_before):
            cross_account_detected = True
    if tags.get("CrossAccountAccess") or tags.get("ExternalDependency"):
        cross_account_detected = True
        unsupported_condition = True

    if cross_account_detected or unsupported_condition:
        observations.append(
            {
                "id": "obs-external-policy",
                "kind": "config_evidence",
                "source_revision": source_revision,
                "citation": f"{Path(source_file).name if source_file else 'hcl'}",
                "detail": "Bucket policy or tags reference cross-account/conditional access outside S3 Public Access Block semantics.",
            }
        )

    # Check advisory runtime observations if any
    matched_advisory = next(
        (a for a in (advisory_rows or []) if a.get("resource_id") in (canonical_id, res_name)),
        None,
    )
    if matched_advisory and matched_advisory.get("observations"):
        for idx, adv in enumerate(matched_advisory["observations"][:5]):
            observations.append(
                {
                    "id": f"obs-advisory-{idx+1}",
                    "kind": "observed_activity" if adv.get("inspection_scope") == "event" else "config_evidence",
                    "source_revision": str(adv.get("revision")),
                    "citation": f"advisory:{adv.get('source')}",
                    "detail": f"{adv.get('source')} reported {adv.get('value')} (observed_at={adv.get('observed_at')}).",
                }
            )
    else:
        observations.append(
            {
                "id": "obs-runtime-none",
                "kind": "observed_activity",
                "source_revision": source_revision,
                "citation": "runtime:none",
                "detail": "No live CloudTrail/S3 access logs or AWS GetPublicAccessBlock observation in repository scan.",
            }
        )

    unknowns: List[str] = [
        "Live cloud state and post-deployment service continuity cannot be observed from source code alone.",
    ]
    if cross_account_detected or unsupported_condition:
        unknowns.append(
            "Cross-account or conditional bucket policy effective access is unresolved in static HCL evaluation."
        )
    if not reader_principals:
        unknowns.append("No IAM service-reader edge modeled in graph; verify whether any application reads this bucket.")

    interpretations = [
        "Missing or incomplete S3 Public Access Block allows covered public ACLs or policies if configured."
        if finding.get("rule_id") in SUPPORTED_WORKFLOW_RULES
        else f"The source scanner raised {finding.get('rule_id')} for the reported Terraform resource.",
    ]
    if reader_principals and finding.get("rule_id") in SUPPORTED_WORKFLOW_RULES:
        interpretations.append(
            f"Same-account IAM reader(s) ({', '.join(r['principal'] for r in reader_principals)}) use IAM identity policies, "
            "which S3 Public Access Block preserves when no public ACL/anonymous policy is relied upon."
        )
    if str(tags.get("IntendedAccess") or "").lower() == "public":
        interpretations.append(
            "Resource tags declare IntendedAccess=public; applying full Block Public Access would contradict declared site intent."
        )

    return {
        "worker": "investigation",
        "status": "completed",
        "affected_resource": {
            "resource_id": finding.get("resource_id"),
            "canonical_resource_id": canonical_id,
            "resource_name": res_name,
            "resource_address": finding.get("resource_address"),
            "resource_type": finding.get("resource_type"),
            "bucket_node_id": bucket_node_id,
            "data_class": (inv_row or {}).get("data_class") or tags.get("DataClassification"),
            "source_file": source_file,
        },
        "observations": observations,
        "model_relationships": modeled_relationships,
        "reader_principals": reader_principals,
        "plausible_interpretations": interpretations,
        "unknowns": unknowns,
        "flags": {
            "cross_account_detected": cross_account_detected,
            "unsupported_condition": unsupported_condition,
            "has_public_policy_or_acl": has_public_policy_or_acl,
            "intended_public": str(tags.get("IntendedAccess") or tags.get("intended_access") or "").lower() == "public",
            "already_compliant": all(
                attrs.get(k) is True
                for k in ("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets")
            ),
        },
        "coverage_overall": (coverage or {}).get("overall") if isinstance(coverage, dict) else None,
        "source_revision": source_revision,
    }


def run_source_ownership_worker(
    *,
    finding: Dict[str, Any],
    inventory: List[Dict[str, Any]],
    repo_root: Optional[Path],
    base_branch: Optional[str],
    base_sha: Optional[str],
    repo_url: Optional[str],
) -> Dict[str, Any]:
    """Read-only worker: maps finding to tracked source file, module address, CODEOWNERS, and ownership authority."""
    source_file = finding.get("source_file")
    source_type = finding.get("source") or "iac"
    res_name = str(finding.get("resource_name") or finding.get("resource_id") or "")
    res_addr = str(finding.get("resource_address") or "")
    hcl_before = str(finding.get("hcl_before") or "")

    inv_row = next(
        (
            r
            for r in (inventory or [])
            if (res_addr and r.get("address") == res_addr) or (r.get("name") == res_name and r.get("type") == "aws_s3_bucket")
        ),
        None,
    )
    tags = dict((inv_row or {}).get("tags") or {})

    if source_type == "live" or not source_file or "://" in str(source_file):
        return {
            "worker": "source_ownership",
            "status": "unresolved",
            "source_mapping": {
                "tracked": False,
                "source_file": source_file,
                "rel_path": None,
                "repo_root": str(repo_root) if repo_root else None,
                "base_branch": base_branch,
                "base_sha": base_sha,
                "repo_url": repo_url,
                "resource_address": res_addr,
            },
            "authority_status": "missing_source_linkage",
            "accountable_owner": None,
            "data_approver": None,
            "code_reviewers": [],
            "codeowners_authority": "code_reviewer_only",
            "environment": _infer_env_from_path(None, tags),
            "intended_access": tags.get("IntendedAccess") or tags.get("intended_access"),
            "approved_service_readers": [],
            "duplicate_candidates": [],
            "uncertainty_reasons": [
                "Live AWS resource has no verified Terraform source-file and commit linkage; request deployment receipt or run IaC scan."
            ],
        }

    src_path = Path(str(source_file)).resolve()
    root = repo_root.resolve() if repo_root else find_git_root(src_path)
    rel_path: Optional[str] = None
    tracked = False
    if root and src_path.is_relative_to(root):
        rel_path = src_path.relative_to(root).as_posix()
        if base_sha:
            from local_engine.github_pr import _git, _out

            cp = _git(root, "ls-tree", "-r", "--name-only", base_sha, "--", rel_path)
            tracked = cp.returncode == 0 and _out(cp) == rel_path

    code_reviewers = _parse_codeowners(root, rel_path)
    manifest = _load_ownership_manifest(root, src_path)
    services = manifest.get("services") if isinstance(manifest.get("services"), dict) else {}
    buckets_cfg = manifest.get("buckets") if isinstance(manifest.get("buckets"), dict) else {}

    bucket_entry = buckets_cfg.get(res_name) if isinstance(buckets_cfg.get(res_name), dict) else {}
    service_name = bucket_entry.get("service") or tags.get("Service") or tags.get("service")
    service_entry = services.get(service_name, {}) if service_name and isinstance(services.get(service_name), dict) else {}

    environment = (
        bucket_entry.get("environment")
        or _infer_env_from_path(str(source_file), tags)
        or service_entry.get("environment")
    )
    accountable_owner = (
        bucket_entry.get("accountable_owner")
        or service_entry.get("accountable_owner")
        or tags.get("DataOwner")
        or tags.get("Owner")
        or tags.get("owner")
    )
    data_approver = (
        bucket_entry.get("data_approver")
        or service_entry.get("data_approver")
        or accountable_owner
    )
    intended_access = (
        bucket_entry.get("intended_access")
        or tags.get("IntendedAccess")
        or tags.get("intended_access")
        or ("private" if accountable_owner else None)
    )
    approved_readers = list(
        bucket_entry.get("approved_readers")
        or ([tags["ApprovedReader"]] if tags.get("ApprovedReader") else [])
        or service_entry.get("approved_readers")
        or []
    )
    external_dep = bucket_entry.get("external_dependency") or tags.get("ExternalDependency")

    duplicates = _detect_duplicate_resources(inventory, finding)
    uses_meta_loop = bool(re.search(r"\b(count|for_each)\s*=", hcl_before))

    uncertainty: List[str] = []
    if not tracked and root:
        uncertainty.append(f"{rel_path or src_path.name} is not tracked at base commit {base_sha[:12] if base_sha else 'HEAD'}.")
    if uses_meta_loop:
        uncertainty.append(f"{res_addr or res_name} uses count/for_each; automated single-instance repair is unsupported.")
    if not accountable_owner:
        if code_reviewers:
            uncertainty.append(
                f"CODEOWNERS lists code reviewers ({', '.join(code_reviewers)}) but no authoritative data-policy owner is recorded."
            )
        else:
            uncertainty.append("No accountable data owner or service ownership manifest entry found for this resource.")
    if duplicates:
        uncertainty.append(
            f"Found {len(duplicates)} similarly named bucket(s) in repository ({', '.join(d['name'] for d in duplicates)}); "
            "repair must stay pinned to this environment and address."
        )

    authority_status = "resolved"
    if not accountable_owner:
        authority_status = "missing"
    elif duplicates and not environment:
        authority_status = "ambiguous"

    parsed_remote = github_repo_from_remote(repo_url or "")
    return {
        "worker": "source_ownership",
        "status": "completed",
        "source_mapping": {
            "tracked": tracked or (root is None and src_path.is_file()),
            "source_file": str(src_path),
            "rel_path": rel_path or src_path.name,
            "repo_root": str(root) if root else None,
            "base_branch": base_branch,
            "base_sha": base_sha,
            "repo_url": repo_url,
            "repo_owner": parsed_remote[0] if parsed_remote else None,
            "repo_name": parsed_remote[1] if parsed_remote else None,
            "resource_address": res_addr,
            "uses_count_or_for_each": uses_meta_loop,
        },
        "authority_status": authority_status,
        "environment": environment,
        "service": service_name,
        "accountable_owner": accountable_owner,
        "data_approver": data_approver,
        "code_reviewers": code_reviewers,
        "codeowners_authority": "code_reviewer_only",
        "intended_access": intended_access,
        "approved_service_readers": approved_readers,
        "external_dependency": external_dep,
        "duplicate_candidates": duplicates,
        "uncertainty_reasons": uncertainty,
    }


def join_branch_outputs(
    *,
    finding: Dict[str, Any],
    investigation: Dict[str, Any],
    source_ownership: Dict[str, Any],
) -> Dict[str, Any]:
    """Deterministic join of Investigation and Source/Ownership branches."""
    inv_res = investigation.get("affected_resource") or {}
    src_map = source_ownership.get("source_mapping") or {}

    if inv_res.get("source_revision") and src_map.get("base_sha"):
        pass  # both pinned to run source revision

    # Combine modeled reader principals from graph with declared approved readers from ownership
    modeled_readers = [r["principal"] for r in (investigation.get("reader_principals") or []) if r.get("principal")]
    declared_readers = list(source_ownership.get("approved_service_readers") or [])
    all_readers = sorted(set(declared_readers or modeled_readers))

    operation = workflow_repairs.OPERATIONS.get(finding.get("rule_id"))
    obligations: List[Dict[str, Any]] = [
        {
            "id": "deny_public_access",
            "kind": "desired_denial",
            "description": "Block all four S3 Public Access Block vectors (ACLs and public bucket policies).",
            "status": "pending",
        }
    ]
    if operation:
        obligations = [{
            "id": "source_rule_check", "kind": "source_verification",
            "description": f"Clear {finding.get('rule_id')} on the exact Terraform resource without introducing findings.",
            "status": "pending",
        }]
    if all_readers and not operation:
        obligations.append(
            {
                "id": "preserve_approved_read",
                "kind": "protected_read",
                "principal": all_readers[0],
                "principals": all_readers,
                "description": f"Preserve authenticated read access for approved service reader(s): {', '.join(all_readers)}.",
                "status": "pending",
            }
        )
    if operation == "enable_database_encryption":
        obligations.append({
            "id": "database_migration", "kind": "post_deploy_check",
            "description": "Review the Terraform plan, encrypted migration, backups and recovery before applying to an existing database.",
            "status": "pending",
        })
    if (investigation.get("flags") or {}).get("cross_account_detected") or source_ownership.get("external_dependency"):
        obligations.append(
            {
                "id": "cross_account_effective_access",
                "kind": "external_dependency",
                "description": "Cross-account or external dependency effective access requires separate provider/IAM evaluation.",
                "status": "unresolved",
            }
        )
    obligations.append(
        {
            "id": "deployment_continuity",
            "kind": "post_deploy_check",
            "description": "Live cloud closure remains open until authorized deployment evidence and a fresh provider read.",
            "status": "pending",
        }
    )

    owner_question = {
        "question": (
            f"Confirm intended access and protected service read for {inv_res.get('resource_name')} "
            f"({source_ownership.get('environment') or 'unknown-env'})."
        ),
        "environment": source_ownership.get("environment") or "unspecified",
        "resource": inv_res.get("resource_name"),
        "resource_address": inv_res.get("resource_address"),
        "principal": all_readers[0] if all_readers else None,
        "principals": all_readers,
        "intended_access_proposed": source_ownership.get("intended_access") or "private",
        "proposed_obligation": "source_rule_check" if operation else (
            "deny_public_access + preserve_approved_read" if all_readers else "deny_public_access"
        ),
        "repair_input_label": workflow_repairs.INPUT_LABEL.get(operation),
        "expected_role": "data_owner",
        "suggested_actor": source_ownership.get("data_approver") or source_ownership.get("accountable_owner"),
        "code_reviewers": source_ownership.get("code_reviewers") or [],
        "default_expiry_days": 30,
    }

    return {
        "joined_at": _now_iso(),
        "resource_name": inv_res.get("resource_name"),
        "resource_address": inv_res.get("resource_address"),
        "source_file": src_map.get("source_file"),
        "rel_path": src_map.get("rel_path"),
        "base_sha": src_map.get("base_sha"),
        "base_branch": src_map.get("base_branch"),
        "authority_status": source_ownership.get("authority_status"),
        "intended_access": source_ownership.get("intended_access"),
        "approved_service_readers": all_readers,
        "modeled_readers": modeled_readers,
        "obligations": obligations,
        "owner_question": owner_question,
        "uncertainties": list(investigation.get("unknowns") or []) + list(source_ownership.get("uncertainty_reasons") or []),
    }


# -----------------------------------------------------------------------------
# Repair Drafter & Independent Verifier
# -----------------------------------------------------------------------------

def _run_airlock_projection(finding: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    from privacy.airlock.airlock import run_airlock
    from privacy.vault.vault import TokenVault

    vault_db, vault_key = get_vault_paths()
    vault = TokenVault(db_path=vault_db, key_path=vault_key)
    raw_rid = finding.get("canonical_resource_id") or finding.get("resource_name") or finding.get("resource_id") or finding["finding_id"]
    if re.fullmatch(r"[A-Z_]+_[0-9]+", str(raw_rid)):
        raw_rid = finding.get("resource_name") or finding.get("resource_address") or finding["finding_id"]
    air_record = {
        "finding_id": finding["finding_id"],
        "resource_id": raw_rid,
        "resource_type": finding.get("resource_type") or "AWSS3Bucket",
        "attributes": dict(finding.get("attributes") or {}),
    }
    policy_dir = get_policy_dir()
    if finding.get("rule_id") == s3_contract.RULE:
        s3_contract.check_policy(policy_dir)
    return run_airlock(air_record, finding["rule_id"], vault=vault, policy_dir=policy_dir)


def _rehydrate_patch(patch: Dict[str, Any], receipt: Dict[str, Any]) -> Dict[str, Any]:
    tokens = receipt.get("tokens") or {}
    if not tokens:
        return patch
    from privacy.vault.tokenizer import rehydrate
    from privacy.vault.vault import TokenVault

    vault_db, vault_key = get_vault_paths()
    vault = TokenVault(db_path=vault_db, key_path=vault_key)
    return rehydrate(patch, tokens, vault=vault)


def _draft_repair_candidate(
    *,
    finding: Dict[str, Any],
    join_summary: Dict[str, Any],
    investigation: Dict[str, Any],
    source_ownership: Dict[str, Any],
    owner_decision: Dict[str, Any],
    execution_profile: str,
    workspace_id: str,
    retrieval_registry: Optional[RetrievalRegistry] = None,
    ollama_generator: Optional[Callable[[Dict[str, Any], str], List[Dict[str, Any]]]] = None,
    ollama_status_override: Optional[Dict[str, Any]] = None,
    model_trace: Optional[Callable[[int, str, str], None]] = None,
) -> Dict[str, Any]:
    """Draft a Patch-IR candidate or structured abstention under strict deterministic boundaries."""
    rule_id = str(finding.get("rule_id") or "")
    flags = investigation.get("flags") or {}
    src_map = source_ownership.get("source_mapping") or {}

    def abstain(reason: str, *, kind: str = "abstained") -> Dict[str, Any]:
        return {
            "abstained": True,
            "abstention_kind": kind,
            "reason": reason,
            "tier_used": "T3",
            "generator_model": "abstention",
            "patch_ir": {
                "finding_id": finding["finding_id"],
                "resource_ref": "RESOURCE_1",
                "ops": [{"op": "escalate", "reason": reason[:300]}],
                "rationale_ref": rule_id,
            },
            "rag_trace": None,
            "model_metadata": None,
        }

    # Pre-draft deterministic abstention checks
    operation = workflow_repairs.OPERATIONS.get(rule_id)
    if rule_id not in SUPPORTED_WORKFLOW_RULES and (not operation or execution_profile != "ollama"):
        return abstain(f"No {execution_profile} workflow repair contract for {rule_id}.")
    if rule_id in SUPPORTED_WORKFLOW_RULES and flags.get("already_compliant"):
        return abstain("Bucket already has all four S3 Public Access Block settings enabled; no change needed.", kind="already_compliant")
    if owner_decision.get("decision") != "confirmed":
        return abstain(f"Owner decision is {owner_decision.get('decision')!r}; no automated repair drafted.", kind="owner_blocked")
    if str(owner_decision.get("intended_access") or "").lower() == "public":
        return abstain("Owner confirmed this asset is intentionally public; full Block Public Access is inappropriate.", kind="intended_public")
    if source_ownership.get("authority_status") in ("missing", "ambiguous", "missing_source_linkage"):
        return abstain("Ownership or source authority is unresolved; routed to manual review.", kind="missing_authority")
    if src_map.get("uses_count_or_for_each"):
        return abstain("Resource uses count/for_each meta-argument; automated patch generation is disabled.", kind="unsupported_condition")
    if flags.get("cross_account_detected") or flags.get("unsupported_condition") or source_ownership.get("external_dependency"):
        return abstain(
            "Cross-account or conditional policy / external business dependency detected; effective access cannot be proven by S3 Block Public Access alone.",
            kind="unsupported_condition",
        )

    if operation:
        model = agent_llm.reasoning_model(ollama_status_override)
        if not model:
            return abstain("The configured local reasoning model is unavailable.", kind="model_unavailable")
        try:
            supplied = workflow_repairs.validate_input(operation, owner_decision.get("repair_input") or "")
        except ValueError as exc:
            return abstain(str(exc), kind="owner_blocked")

        trace = model_trace or (lambda *_: None)
        observations = {
            "open_policy_context": lambda: {
                "candidate_operation": operation,
                "owner_confirmed": True,
                "input_requirements_met": True,
                "tracked": bool(src_map.get("tracked")),
                "external_dependency": bool(source_ownership.get("external_dependency")),
            },
        }
        try:
            selected = agent_llm.consult(
                model=model,
                objective=(
                    "Inspect open_policy_context first. Then select the candidate operation when owner_confirmed, "
                    "input_requirements_met and tracked are true and external_dependency is false. Otherwise abstain."
                ),
                context={"rule": rule_id, "allowed_operation": operation},
                inspections=observations,
                decisions=(operation, "abstain"),
                trace=trace,
            )
        except (OSError, ValueError, KeyError, TypeError) as exc:
            trace(5, "failed", f"Local repair model unavailable or invalid ({type(exc).__name__}).")
            return abstain("The local repair model did not return an eligible proposal. Retry drafting or request human review.",
                           kind="model_unavailable")
        if selected == "abstain":
            return abstain("The local model abstained. An owner can review the evidence or retry drafting.")
        return {
            "abstained": False,
            "tier_used": "T1",
            "generator_model": model,
            "general_operation": {"operation": selected, "repair_input": supplied},
            "patch_ir": {"finding_id": finding["finding_id"], "operation": selected},
            "model_metadata": {
                "model_name": model,
                "model_digest": _get_ollama_model_digest(model),
                "prompt_version": agent_llm.RUNTIME_VERSION,
                "tool_version": agent_llm.RUNTIME_VERSION,
                "projection_policy": "bounded-rule-and-evidence-metadata",
            },
        }

    # Privacy Airlock projection (fail closed)
    sanitized, airlock_receipt = _run_airlock_projection(finding)
    rag_trace = None
    model_metadata = None
    patch_ir = None
    tier_used = "T0"
    generator_model = "deterministic_template"
    fallback_reason = None

    if execution_profile == "ollama":
        reg = retrieval_registry or RetrievalRegistry()
        rag_trace = reg.query(
            workspace_id=workspace_id,
            role="security_reviewer",
            rule_id=rule_id,
            resource_type=str(finding.get("resource_type") or "AWSS3Bucket"),
        )
        ollama_policy_enabled = os.environ.get("ARGUS_OLLAMA_ENABLED", "1").strip() != "0"
        if not ollama_policy_enabled:
            fallback_reason = (
                "Ollama disabled by operator configuration (ARGUS_OLLAMA_ENABLED=0); "
                "used deterministic T0 template."
            )
        else:
            o_status = ollama_status_override if ollama_status_override is not None else check_ollama_status()
            sft_ready = bool(o_status.get("running") and o_status.get("argus_sft_ready"))
            if sft_ready:
                model_digest = _get_ollama_model_digest(APPROVED_OLLAMA_MODEL, o_status)
                trace = model_trace or (lambda *_: None)
                trace(1, "in_progress", f"{APPROVED_OLLAMA_MODEL} is drafting a Public Access Block repair from the scoped inputs.")
                try:
                    if ollama_generator is not None:
                        candidates = ollama_generator(sanitized, APPROVED_OLLAMA_MODEL)
                    else:
                        from remediate.local_model import generate as t1_generate

                        candidates = t1_generate(sanitized, n=1, model=APPROVED_OLLAMA_MODEL)
                except Exception as exc:
                    candidates = []
                    fallback_reason = f"Ollama invocation failed ({type(exc).__name__}); fell back to deterministic T0 template."
                model_metadata = {
                    "model_name": APPROVED_OLLAMA_MODEL,
                    "model_digest": model_digest,
                    "prompt_version": PROMPT_VERSION,
                    "tool_version": TOOL_VERSION,
                    "projection_policy": PROJECTION_POLICY,
                    "rag_corpus_version": rag_trace.get("corpus_version") if rag_trace else None,
                    "rag_doc_ids": [d["doc_id"] for d in (rag_trace or {}).get("admitted") or []],
                }
                valid_candidate = None
                for cand in candidates or []:
                    if isinstance(cand, dict) and s3_contract.permits_patch(sanitized, cand):
                        valid_candidate = cand
                        break
                if valid_candidate is not None:
                    patch_ir = valid_candidate
                    tier_used = "T1"
                    generator_model = APPROVED_OLLAMA_MODEL
                    trace(1, "completed", f"{APPROVED_OLLAMA_MODEL} returned a proposal that passed the repair contract.")
                else:
                    if not fallback_reason:
                        fallback_reason = (
                            f"Ollama {APPROVED_OLLAMA_MODEL} produced no contract-valid Patch-IR; "
                            "fell back to deterministic T0 template."
                        )
                    trace(1, "unresolved", fallback_reason)
            else:
                fallback_reason = (
                    f"Approved local model {APPROVED_OLLAMA_MODEL} is unavailable; "
                    "used deterministic T0 template (no unapproved model substitution)."
                )

    if patch_ir is None:
        from remediate.templates import match as t0_match

        patch_ir = t0_match(sanitized)
        tier_used = "T0"
        generator_model = "deterministic_template"

    if patch_ir is None:
        return abstain("Deterministic template returned no applicable operations for this finding.")

    rehydrated = _rehydrate_patch(patch_ir, airlock_receipt)
    return {
        "abstained": False,
        "tier_used": tier_used,
        "generator_model": generator_model,
        "fallback_reason": fallback_reason,
        "patch_ir": patch_ir,
        "rehydrated_patch": rehydrated,
        "sanitized_record": sanitized,
        "airlock_receipt": {
            "receipt_id": airlock_receipt.get("receipt_id"),
            "record_sha256": airlock_receipt.get("record_sha256"),
            "projected_fields": airlock_receipt.get("projected_fields"),
            "tokens_count": len(airlock_receipt.get("tokens") or {}),
            "leaked_to_network": False,
        },
        "rag_trace": rag_trace,
        "model_metadata": model_metadata,
    }


def _simulate_patched_hcl_and_validate(
    source_file: Path,
    patch_text: str,
    rel_path: str,
) -> Tuple[bool, str]:
    """Apply diff in memory/temp and parse with python-hcl2 to verify valid Terraform syntax."""
    import hcl2
    import tempfile
    import shutil

    raw_diff = strip_patch_header(patch_text)
    if not raw_diff.strip():
        return False, "Empty unified diff."
    tmpdir = tempfile.mkdtemp(prefix="argus-hcl-check-")
    try:
        target = Path(tmpdir) / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source_file.read_bytes())
        ok, msg = git_apply_check(raw_diff, Path(tmpdir))
        if not ok:
            return False, f"git apply --check failed: {msg}"
        from local_engine.remediation import _run

        git_bin = shutil.which("git")
        if git_bin:
            cp = _run([git_bin, "-C", tmpdir, "apply", "-"], input_bytes=raw_diff.encode("utf-8"))
            if cp.returncode != 0:
                return False, "git apply failed during syntax validation."
        parsed = hcl2.loads(target.read_text(encoding="utf-8"))
        if not isinstance(parsed, dict):
            return False, "Patched HCL did not parse into a valid Terraform structure."
        return True, "Patched HCL parses cleanly (python-hcl2) and applies via git apply --check."
    except Exception as exc:
        return False, f"HCL validation error: {exc}"
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def run_independent_verifier(
    *,
    finding: Dict[str, Any],
    draft: Dict[str, Any],
    join_summary: Dict[str, Any],
    investigation: Dict[str, Any],
    source_ownership: Dict[str, Any],
    graph_ctx: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Deterministic verifier independent of model agreement."""
    if draft.get("abstained"):
        return {
            "passed": False,
            "eligible_for_pr": False,
            "outcome": "abstained",
            "checks": {"abstained": True},
            "obligations": join_summary.get("obligations") or [],
            "reasons": [draft.get("reason") or "Repair worker abstained."],
            "diff_artifact": None,
        }

    if draft.get("general_operation"):
        src_map = source_ownership.get("source_mapping") or {}
        try:
            result = workflow_repairs.render_and_check(finding, src_map, **draft["general_operation"])
            checks = result["checks"]
            reasons = [f"Source verification did not pass {name}." for name, passed in checks.items() if not passed]
        except (OSError, ValueError, RuntimeError) as exc:
            result = None
            checks = {"general_source_verification": False}
            reasons = [str(exc) if isinstance(exc, ValueError) else f"Source verification failed ({type(exc).__name__})."]
        passed = bool(result and all(checks.values()))
        artifact = None
        if passed:
            raw_diff = result["raw_diff"]
            bound = dict(finding, patch_ir=draft["patch_ir"], diff={"before": src_map["base_sha"], "after": raw_diff})
            artifact = {
                "diff_text": raw_diff, "raw_diff": raw_diff,
                "diff_hash": _sha256_text(raw_diff), "proposal_digest": proposal_digest(bound),
                "tracked_files": result["tracked_files"], "summary": draft["general_operation"]["operation"],
                **{k: src_map.get(k) for k in ("base_sha", "base_branch", "repo_root", "repo_url", "repo_owner", "repo_name")},
            }
        obligations = []
        for entry in join_summary.get("obligations") or []:
            if entry["id"] == "source_rule_check":
                entry = dict(entry, status="pass" if passed else "fail", basis="source", detail=(
                    "Independent pinned pre/post OPA scans cleared the exact source finding."
                    if passed else " ".join(reasons)
                ))
            obligations.append(entry)
        return {
            "passed": passed, "eligible_for_pr": passed, "outcome": "pass" if passed else "fail",
            "checks": checks, "obligations": obligations, "reasons": reasons, "diff_artifact": artifact,
        }

    policy_dir = get_policy_dir()
    rule_id = str(finding.get("rule_id") or "")
    sanitized = draft["sanitized_record"]
    patch_ir = draft["patch_ir"]
    rehydrated = draft["rehydrated_patch"]

    checks: Dict[str, Any] = {}
    reasons: List[str] = []

    # 1. Policy contract & allowlist
    if rule_id == s3_contract.RULE:
        s3_contract.check_policy(policy_dir)
        contract_ok = s3_contract.permits_patch(sanitized, patch_ir)
    else:
        # dpdp.rule6_public_exposure uses the same 4 boolean PAB flags allowlist
        ops = patch_ir.get("ops") or []
        contract_ok = bool(ops) and all(
            isinstance(o, dict) and o.get("op") == "set_attr" and o.get("attr") in s3_contract.FLAGS and o.get("value") is True
            for o in ops
        )
    checks["contract_allowlist"] = contract_ok
    if not contract_ok:
        reasons.append("Candidate violates S3 Public Access Block change allowlist.")

    # 2. OPA / Rego verification gate
    opa_bin = find_opa_binary()
    gate_ok = False
    if opa_bin:
        from ml.mutation_engine.qa.gate_stub import gate_many
        from verify.gate import verify

        gres = verify(
            {"record": sanitized, "patch": patch_ir, "raw_finding": finding, "rehydrated_patch": rehydrated},
            graph_ctx=graph_ctx,
            gate_many=gate_many,
        )
        gate_ok = bool(gres.get("passed") and gres.get("outcome") == "fixed")
        checks["opa_gate"] = gate_ok
        checks["opa_used"] = True
        if not gate_ok:
            reasons.extend(gres.get("reasons") or ["OPA verification gate rejected candidate."])
    else:
        # Fallback deterministic Rego mirror when OPA missing
        from local_engine.scanners.terraform_scanner import _fallback_eval
        from remediate.compiler import apply_ops

        after_fields = apply_ops(dict(finding.get("attributes") or {}), rehydrated)
        after_fields["resource_type"] = finding.get("resource_type") or "AWSS3Bucket"
        deny_after, _ = _fallback_eval(after_fields)
        gate_ok = rule_id not in deny_after
        checks["opa_gate"] = gate_ok
        checks["opa_used"] = False
        if not gate_ok:
            reasons.append(f"Rule {rule_id} still triggers on post-patch attributes.")

    # 3. Exact unified diff generation + git apply --check + HCL2 validation
    src_map = source_ownership.get("source_mapping") or {}
    built = build_unified_patch(
        dict(finding, patch_ir=rehydrated, escalated=False, auto_apply_status="NEEDS_APPROVAL"),
        verify=True,
    )
    # On Windows (core.autocrlf=true), git objects at base_sha are LF while working tree files may be CRLF.
    # Ensure the frozen diff applies cleanly to base_sha's git tree before freezing its SHA-256.
    if built.get("ok") and src_map.get("tracked") and src_map.get("repo_root") and src_map.get("base_sha"):
        import shutil as _shutil
        import tempfile as _tempfile
        from local_engine.github_pr import _git as _gh_git

        _repo_r = Path(src_map["repo_root"])
        _base_sha = str(src_map["base_sha"])
        _raw_d = strip_patch_header(built["patch"])
        _tmpdir = _tempfile.mkdtemp(prefix="argus-base-chk-")
        try:
            _env = {"GIT_INDEX_FILE": str(Path(_tmpdir) / "index")}
            if _gh_git(_repo_r, "read-tree", _base_sha, env=_env).returncode == 0:
                _ok_base, _ = git_apply_check(_raw_d, _repo_r, cached=True, env=_env)
                if not _ok_base:
                    _lf_raw = _raw_d.replace("\r\n", "\n")
                    if _lf_raw != _raw_d and git_apply_check(_lf_raw, _repo_r, cached=True, env=_env)[0]:
                        _hdr = built["patch"][: len(built["patch"]) - len(_raw_d)]
                        built["patch"] = _hdr + _lf_raw
                        built["applies_cleanly"] = True
        finally:
            _shutil.rmtree(_tmpdir, ignore_errors=True)
    checks["patch_built"] = bool(built.get("ok"))
    checks["applies_cleanly"] = bool(built.get("applies_cleanly"))
    if not built.get("ok"):
        reasons.append(built.get("error") or "Failed to build unified patch.")

    hcl_valid = False
    hcl_note = ""
    if built.get("ok") and finding.get("source_file"):
        rel = (built.get("files") or [src_map.get("rel_path") or Path(finding["source_file"]).name])[0]
        hcl_valid, hcl_note = _simulate_patched_hcl_and_validate(Path(finding["source_file"]), built["patch"], rel)
    checks["hcl_parse_valid"] = hcl_valid
    if built.get("ok") and not hcl_valid:
        reasons.append(hcl_note)

    # 4. Tracked files allowlist: only the target source file (in scope) may change
    files = list(built.get("files") or [])
    scope_ok = bool(files) and all(f.endswith(".tf") for f in files) and len(files) == 1
    checks["tracked_scope_only"] = scope_ok
    if built.get("ok") and not scope_ok:
        reasons.append(f"Changed file set {files} exceeds single in-scope .tf file allowlist.")

    # 5. Independent per-obligation evaluation (including modeled protected read)
    obligations_out: List[Dict[str, Any]] = []
    flags = investigation.get("flags") or {}
    protected_ok = True
    for ob in join_summary.get("obligations") or []:
        ob_copy = dict(ob)
        oid = ob_copy.get("id")
        if oid == "deny_public_access":
            if contract_ok and gate_ok and built.get("ok") and hcl_valid:
                ob_copy["status"] = "pass"
                ob_copy["basis"] = "modeled"
                ob_copy["detail"] = "All 4 Public Access Block flags enforced; rule silent under OPA/Rego evaluation."
            else:
                ob_copy["status"] = "fail"
                ob_copy["basis"] = "modeled"
                ob_copy["detail"] = "; ".join(reasons) or "Public access block check failed."
        elif oid == "preserve_approved_read":
            # Modeled simulation: IAM role/policy access in same account is preserved by S3 PAB
            # UNLESS the reader relies on public ACL / anonymous bucket policy or unmodeled condition,
            # OR any required approved reader principal lacks a modeled CAN_ACCESS edge in the graph.
            modeled_reader_names = {
                str(r.get("principal"))
                for r in (investigation.get("reader_principals") or [])
                if r.get("principal")
            }
            required_readers = [
                str(p)
                for p in (ob_copy.get("principals") or ([ob_copy.get("principal")] if ob_copy.get("principal") else []))
                if p
            ]
            missing_readers = [p for p in required_readers if p not in modeled_reader_names]
            if flags.get("has_public_policy_or_acl"):
                ob_copy["status"] = "fail"
                ob_copy["basis"] = "modeled"
                ob_copy["detail"] = (
                    "Bucket has public ACL or public bucket policy; blocking public policy/ACL may disrupt access "
                    "unless the reader uses a scoped IAM identity policy."
                )
                protected_ok = False
                reasons.append("Protected read obligation failed: public ACL/policy dependency detected.")
            elif not modeled_reader_names or missing_readers:
                missing_lbl = ", ".join(missing_readers) if missing_readers else str(ob_copy.get("principal") or "reader")
                ob_copy["status"] = "unresolved"
                ob_copy["basis"] = "modeled"
                ob_copy["detail"] = (
                    f"Named reader {missing_lbl} has no modeled IAM CAN_ACCESS edge in the scan graph; "
                    "cannot simulate continuity."
                )
                protected_ok = False
                reasons.append(f"Protected read obligation unresolved: {missing_lbl} not modeled in graph.")
            else:
                ob_copy["status"] = "pass"
                ob_copy["basis"] = "modeled"
                ob_copy["detail"] = (
                    f"Modeled check: {', '.join(required_readers) or ob_copy.get('principal')} reads via IAM policy edge (CAN_ACCESS); "
                    "diff modifies only aws_s3_bucket_public_access_block and leaves IAM policies untouched."
                )
        elif oid == "cross_account_effective_access":
            ob_copy["status"] = "unresolved"
            ob_copy["basis"] = "modeled"
            ob_copy["detail"] = "Cross-account effective access cannot be proven without live AWS IAM/KMS evaluation."
        elif oid == "deployment_continuity":
            ob_copy["status"] = "pending"
            ob_copy["basis"] = "live_required"
            ob_copy["detail"] = "Requires authorized deployment evidence and a fresh provider read."
        obligations_out.append(ob_copy)

    checks["protected_read_modeled"] = protected_ok

    passed = bool(contract_ok and gate_ok and built.get("ok") and built.get("applies_cleanly") and hcl_valid and scope_ok and protected_ok)
    diff_artifact = None
    if built.get("ok"):
        raw_diff = strip_patch_header(built["patch"])
        diff_hash = _sha256_text(raw_diff)
        finding_for_digest = dict(finding, patch_ir=rehydrated, diff={"before": finding.get("hcl_before"), "after": raw_diff})
        prop_digest = proposal_digest(finding_for_digest)
        diff_artifact = {
            "diff_text": built["patch"],
            "raw_diff": raw_diff,
            "diff_hash": diff_hash,
            "proposal_digest": prop_digest,
            "tracked_files": files,
            "summary": built.get("summary"),
            "base_sha": src_map.get("base_sha"),
            "base_branch": src_map.get("base_branch"),
            "repo_root": src_map.get("repo_root") or built.get("repo_root"),
            "repo_url": src_map.get("repo_url"),
            "repo_owner": src_map.get("repo_owner"),
            "repo_name": src_map.get("repo_name"),
            "hcl_validation": hcl_note,
        }

    return {
        "passed": passed,
        "eligible_for_pr": passed,
        "outcome": "pass" if passed else "fail",
        "checks": checks,
        "obligations": obligations_out,
        "reasons": reasons,
        "diff_artifact": diff_artifact,
    }


# -----------------------------------------------------------------------------
# Coordinator
# -----------------------------------------------------------------------------

class WorkflowCoordinator:
    """Versioned deterministic coordinator driving bounded workers and durable transitions."""

    def __init__(self, store: WorkflowStore, retrieval: Optional[RetrievalRegistry] = None):
        self.store = store
        self.retrieval = retrieval or RetrievalRegistry()

    def _trace(
        self,
        run_id: str,
        workspace_id: str,
        *,
        step_id: str,
        agent: str,
        title: str,
        status: str,
        thought: str,
        observation: Optional[str] = None,
        tool: Optional[str] = None,
        status_override: Optional[str] = None,
    ) -> None:
        self.store.record_trace_step(
            run_id,
            workspace_id=workspace_id,
            step_id=step_id,
            agent=agent,
            title=title,
            status=status,
            thought=thought,
            observation=observation,
            tool=tool,
            status_override=status_override,
        )

    def start_run(
        self,
        *,
        workspace_id: str,
        finding: Dict[str, Any],
        scan_id: Optional[str],
        source_revision: Optional[str],
        graph: Dict[str, Any],
        inventory: List[Dict[str, Any]],
        coverage: Optional[Dict[str, Any]] = None,
        repo_meta: Optional[Dict[str, Any]] = None,
        execution_profile: str = "rules_only",
        idempotency_key: Optional[str] = None,
        advisory_rows: Optional[List[Dict[str, Any]]] = None,
        worker_timeout_sec: float = 30.0,
        async_mode: bool = False,
        step_delay_sec: float = 0.0,
    ) -> Tuple[Dict[str, Any], bool]:
        """Create a workflow run and execute Investigation and Source/Ownership in sequence."""
        if execution_profile not in ("rules_only", "ollama"):
            execution_profile = "rules_only"

        repo_info = dict(repo_meta or {})
        src_file = finding.get("source_file")
        repo_root = Path(repo_info["repo_root"]) if repo_info.get("repo_root") else (find_git_root(Path(src_file)) if src_file and "://" not in str(src_file) else None)
        base_branch = repo_info.get("branch") or repo_info.get("base_branch")
        base_sha = repo_info.get("commit_full") or repo_info.get("commit") or source_revision
        repo_url = repo_info.get("repo_url")

        if repo_root and (not base_sha or len(str(base_sha)) < 12 or not repo_url):
            try:
                insp = inspect_repo_revision(repo_root)
                base_sha = base_sha if (base_sha and len(str(base_sha)) >= 40) else insp["head_sha"]
                base_branch = base_branch or insp.get("branch") or "main"
                repo_url = repo_url or insp.get("remote_url")
            except Exception:
                pass

        pinned_rev = str(base_sha or source_revision or scan_id or "unpinned")
        res_label = finding.get("resource_address") or finding.get("resource_name") or finding["finding_id"]
        node_count = len((graph or {}).get("nodes") or [])
        edge_count = len((graph or {}).get("edges") or [])

        run, created = self.store.create_run(
            workspace_id=workspace_id,
            scan_id=scan_id,
            source_revision=pinned_rev,
            finding_id=finding["finding_id"],
            finding_identity=finding_identity(finding),
            rule_id=finding["rule_id"],
            resource_id=finding.get("resource_id"),
            resource_address=finding.get("resource_address"),
            execution_profile=execution_profile,
            idempotency_key=idempotency_key,
            initial_state={
                "resource_name": finding.get("resource_name"),
                "repo_meta": {
                    "repo_root": str(repo_root) if repo_root else None,
                    "repo_url": repo_url,
                    "base_branch": base_branch or "main",
                    "base_sha": base_sha,
                    "subpath": repo_info.get("subpath"),
                },
                "finding_snapshot": {
                    "finding_id": finding["finding_id"],
                    "rule_id": finding["rule_id"],
                    "title": finding.get("title"),
                    "resource_id": finding.get("resource_id"),
                    "canonical_resource_id": finding.get("canonical_resource_id"),
                    "resource_name": finding.get("resource_name"),
                    "resource_type": finding.get("resource_type"),
                    "resource_address": finding.get("resource_address"),
                    "source": finding.get("source"),
                    "source_file": finding.get("source_file"),
                    "hcl_before": finding.get("hcl_before"),
                    "attributes": copy.deepcopy(finding.get("attributes") or {}),
                },
                "agent_trace": [
                    {
                        "step_id": "coord_scope",
                        "agent": "Coordinator",
                        "title": "Pin workspace revision",
                        "status": "completed",
                        "thought": (
                            f"Pinned {finding['rule_id']} on {res_label} to revision {pinned_rev[:12]} "
                            f"({node_count} graph nodes, {edge_count} edges, {len(inventory or [])} inventory resources)."
                        ),
                        "observation": f"Profile={execution_profile}; starting the investigation.",
                        "tool": "workflow_store.create_run",
                        "started_at": _now_iso(),
                        "updated_at": _now_iso(),
                    }
                ],
                "timeline": [
                    {
                        "at": _now_iso(),
                        "revision": 1,
                        "event": "run_created",
                        "detail": f"Pinned to scan {scan_id or 'local'} revision {pinned_rev[:12]}.",
                    }
                ],
            },
        )
        if not created:
            return run, False

        run_id = run["run_id"]
        effective_delay = float(step_delay_sec if step_delay_sec > 0 else (0.28 if async_mode else 0.0))

        # Seed initial in_progress steps before returning (or running inline)
        self._trace(
            run_id,
            workspace_id,
            step_id="investigation",
            agent="Investigation Worker",
            title="Inspect graph relationships",
            status="in_progress",
            thought=f"Traversing {edge_count} modeled graph edges reaching {res_label} and parsing resource attributes...",
            tool="run_investigation_worker",
            status_override="investigating" if async_mode else None,
        )
        if async_mode:
            t = threading.Thread(
                target=self._execute_workers_and_join_safe,
                kwargs={
                    "run": run,
                    "workspace_id": workspace_id,
                    "finding": finding,
                    "graph": graph,
                    "inventory": inventory,
                    "coverage": coverage,
                    "advisory_rows": advisory_rows,
                    "repo_root": repo_root,
                    "base_branch": base_branch or "main",
                    "base_sha": base_sha,
                    "repo_url": repo_url,
                    "pinned_rev": pinned_rev,
                    "worker_timeout_sec": worker_timeout_sec,
                    "step_delay_sec": effective_delay,
                },
                daemon=True,
                name=f"argus-wf-start-{run_id[:8]}",
            )
            t.start()
            return self.store.get_run(run_id, workspace_id=workspace_id), True

        updated = self._execute_workers_and_join(
            run=run,
            workspace_id=workspace_id,
            finding=finding,
            graph=graph,
            inventory=inventory,
            coverage=coverage,
            advisory_rows=advisory_rows,
            repo_root=repo_root,
            base_branch=base_branch or "main",
            base_sha=base_sha,
            repo_url=repo_url,
            pinned_rev=pinned_rev,
            worker_timeout_sec=worker_timeout_sec,
            step_delay_sec=effective_delay,
        )
        return updated, True

    def _execute_workers_and_join_safe(self, **kwargs: Any) -> None:
        try:
            self._execute_workers_and_join(**kwargs)
        except Exception as exc:
            run = kwargs["run"]
            ws = kwargs["workspace_id"]
            self._trace(
                run["run_id"],
                ws,
                step_id="evidence_join",
                agent="Coordinator",
                title="Investigation workflow failed",
                status="failed",
                thought=f"Background worker execution encountered an error: {exc}",
                tool="coordinator",
            )
            try:
                latest = self.store.get_run(run["run_id"], workspace_id=ws)
                if latest["status"] == "investigating" and latest["revision"] == run["revision"]:
                    self.store.transition_run(
                        run["run_id"],
                        workspace_id=ws,
                        expected_revision=latest["revision"],
                        new_status="failed",
                        patch_state={"worker_error": str(exc)},
                        timeline_event={"event": "workers_failed", "detail": str(exc)},
                    )
            except Exception:
                pass

    def _execute_workers_and_join(
        self,
        *,
        run: Dict[str, Any],
        workspace_id: str,
        finding: Dict[str, Any],
        graph: Dict[str, Any],
        inventory: List[Dict[str, Any]],
        coverage: Optional[Dict[str, Any]],
        advisory_rows: Optional[List[Dict[str, Any]]],
        repo_root: Optional[Path],
        base_branch: str,
        base_sha: Optional[str],
        repo_url: Optional[str],
        pinned_rev: str,
        worker_timeout_sec: float,
        step_delay_sec: float = 0.0,
    ) -> Dict[str, Any]:
        run_id = run["run_id"]
        if step_delay_sec > 0:
            time.sleep(step_delay_sec)
        lease_secs = max(1, int(round(float(worker_timeout_sec))))
        workers = (
            (
                "investigation", "Investigation Worker", "Inspect graph relationships",
                "Inspecting resource exposure, modeled readers, and scanner evidence.",
                run_investigation_worker,
                dict(finding=finding, graph=graph, inventory=inventory, source_revision=pinned_rev,
                     coverage=coverage, advisory_rows=advisory_rows),
            ),
            (
                "source_ownership", "Source & Ownership Worker", "Find the tracked file and accountable owner",
                f"Checking source and ownership metadata at {pinned_rev[:12]}.",
                run_source_ownership_worker,
                dict(finding=finding, inventory=inventory, repo_root=repo_root, base_branch=base_branch or "main",
                     base_sha=base_sha, repo_url=repo_url),
            ),
        )
        results: Dict[str, Any] = {}
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="argus-wf")
        # A timed-out synchronous worker can finish in its thread, but its result is never admitted.
        timed_out = False
        try:
            for node, agent, title, task_summary, worker, arguments in workers:
                self._trace(run_id, workspace_id, step_id=node, agent=agent, title=title,
                            status="in_progress", thought=task_summary, tool=worker.__name__)
                task = self.store.create_task(run_id, node_id=node, expected_run_revision=run["revision"],
                                              lease_owner=agent, lease_seconds=lease_secs)
                if node != "investigation" and step_delay_sec > 0:
                    time.sleep(step_delay_sec)
                future = pool.submit(worker, **arguments)
                try:
                    result = future.result(timeout=worker_timeout_sec)
                except Exception as exc:
                    timed_out = isinstance(exc, TimeoutError)
                    future.cancel()
                    error = f"{type(exc).__name__}: {exc or 'worker timed out'}"
                    result = {"worker": node, "status": "failed", "error": error, "timeout_reason": error}
                    self.store.complete_task(task["task_id"], expected_run_revision=run["revision"],
                                             status="failed", result=result)
                    self._trace(run_id, workspace_id, step_id=node, agent=agent, title=title,
                                status="failed", thought=error, tool=worker.__name__)
                    return self.store.transition_run(
                        run_id, workspace_id=workspace_id, expected_revision=run["revision"], new_status="failed",
                        patch_state={**results, node: result, "worker_error": f"{node}: {error}"},
                        timeline_event={"event": "workers_failed", "detail": f"{node}: {error}"},
                    )
                accepted, reason = self.store.complete_task(
                    task["task_id"], expected_run_revision=run["revision"], status=result["status"], result=result,
                )
                if not accepted:
                    raise WorkflowConflictError(f"Worker result rejected ({reason}).")
                results[node] = result
                if node == "investigation":
                    readers = [r["principal"] for r in result.get("reader_principals", []) if r.get("principal")]
                    resource = finding.get("resource_name") or finding["finding_id"]
                    summary = (f"For {resource}, collected {len(result.get('observations') or [])} observation(s) and "
                               f"{len(result.get('model_relationships') or [])} graph relationship(s).")
                    observation = f"Modeled readers: {', '.join(readers) or 'none'}."
                else:
                    path = (result.get("source_mapping") or {}).get("rel_path") or "unmapped"
                    summary = f"Source: {path}. Authority: {result.get('authority_status') or 'unresolved'}."
                    observation = f"Accountable owner: {result.get('accountable_owner') or 'missing'}."
                self._trace(run_id, workspace_id, step_id=node, agent=agent, title=title,
                            status="completed" if result["status"] == "completed" else "unresolved",
                            thought=summary, observation=observation, tool=worker.__name__)
        finally:
            pool.shutdown(wait=not timed_out, cancel_futures=True)

        inv_out = results["investigation"]
        src_out = results["source_ownership"]

        if run.get("execution_profile") == "ollama" and (model := agent_llm.reasoning_model()):
            def trace_investigation(step: int, status: str, summary: str) -> None:
                self._trace(run_id, workspace_id, step_id=f"investigation_model_{step}",
                            agent="Local Investigation Agent", title="Inspect scoped evidence",
                            status=status, thought=summary, tool="local_ollama")

            try:
                advisory = agent_llm.consult(
                    model=model,
                    objective="Inspect the scoped graph and authority summary. Select needs_review if evidence is incomplete; otherwise select evidence_reviewed.",
                    context={"rule": finding["rule_id"]},
                    inspections={
                        "query_graph_neighbors": lambda: {
                            "edge_types": sorted({r["etype"] for r in inv_out["model_relationships"]}),
                            "modeled_reader_count": len(inv_out["reader_principals"]),
                            "coverage": inv_out["coverage_overall"],
                        },
                        "read_ownership_context": lambda: {
                            "tracked_source": bool(src_out.get("source_mapping", {}).get("tracked")),
                            "authority": src_out.get("authority_status"),
                            "ambiguous_candidates": len(src_out.get("duplicate_candidates") or []),
                        },
                    },
                    decisions=("evidence_reviewed", "needs_review"),
                    trace=trace_investigation,
                    timeout=45,
                )
                inv_out["model_review"] = {"model": model, "result": advisory}
            except (OSError, ValueError, KeyError, TypeError):
                trace_investigation(5, "unresolved", "Local reasoning unavailable. Deterministic evidence remains in use.")
        elif run.get("execution_profile") == "ollama":
            self._trace(run_id, workspace_id, step_id="investigation_model_unavailable", agent="Local Investigation Agent",
                        title="Inspect scoped evidence", status="unresolved",
                        thought="The configured local reasoner was unavailable. The investigation used deterministic evidence.",
                        tool="local_ollama")

        self._trace(
            run_id,
            workspace_id,
            step_id="evidence_join",
            agent="Coordinator",
            title="Join evidence branches & derive owner intent question",
            status="in_progress",
            thought="Reconciling Investigation + Source/Ownership outputs and computing obligation baseline...",
            tool="join_branch_outputs",
        )
        if step_delay_sec > 0:
            time.sleep(step_delay_sec)

        ev_inv = self.store.add_evidence(
            run_id=run_id,
            workspace_id=workspace_id,
            kind="investigation",
            source_revision=pinned_rev,
            title=f"Investigation: {finding.get('resource_name') or finding['finding_id']}",
            summary=f"{len(inv_out.get('observations') or [])} observation(s), {len(inv_out.get('model_relationships') or [])} modeled edge(s).",
            data=inv_out,
        )
        ev_src = self.store.add_evidence(
            run_id=run_id,
            workspace_id=workspace_id,
            kind="source_ownership",
            source_revision=pinned_rev,
            title=f"Source & Ownership: {finding.get('resource_address') or finding.get('resource_name')}",
            summary=f"Authority {src_out.get('authority_status')}; owner={src_out.get('accountable_owner') or 'none'}.",
            data=src_out,
        )

        join_summary = join_branch_outputs(finding=finding, investigation=inv_out, source_ownership=src_out)
        t_join = self.store.create_task(run_id, node_id="evidence_join", expected_run_revision=run["revision"], lease_owner="coordinator")
        self.store.complete_task(t_join["task_id"], expected_run_revision=run["revision"], status="completed", result=join_summary)

        q = join_summary.get("owner_question") or {}
        self._trace(
            run_id,
            workspace_id,
            step_id="evidence_join",
            agent="Coordinator",
            title="Join evidence branches & derive owner intent question",
            status="completed",
            thought=(
                f"Joined branches with {len(join_summary.get('obligations') or [])} obligation(s); "
                f"authority={join_summary.get('authority_status')}, duplicate_guard={bool(join_summary.get('duplicates'))}."
            ),
            observation=(
                f"Ready for owner confirmation (proposed intended_access={q.get('intended_access_proposed') or 'private'}"
                + (f", principal={q.get('principal')}" if q.get("principal") else "")
                + ")."
            ),
            tool="join_branch_outputs",
        )

        updated = self.store.transition_run(
            run_id,
            workspace_id=workspace_id,
            expected_revision=run["revision"],
            new_status="awaiting_owner",
            patch_state={
                "investigation": {**inv_out, "evidence_id": ev_inv["evidence_id"]},
                "source_ownership": {**src_out, "evidence_id": ev_src["evidence_id"]},
                "join_summary": join_summary,
                "obligations": join_summary["obligations"],
            },
            timeline_event={
                "event": "branches_joined",
                "detail": "Investigation and source/ownership checks joined; awaiting owner intent confirmation.",
            },
        )
        return updated

    def submit_owner_decision(
        self,
        *,
        run_id: str,
        workspace_id: str,
        expected_revision: int,
        decision: str,
        actor: str,
        role: str = "data_owner",
        intended_access: Optional[str] = None,
        principal: Optional[str] = None,
        environment: Optional[str] = None,
        expiry_days: int = 30,
        rationale: str = "",
        repair_input: str = "",
        execution_profile: Optional[str] = None,
        graph_ctx: Optional[Dict[str, Any]] = None,
        ollama_generator: Optional[Callable[[Dict[str, Any], str], List[Dict[str, Any]]]] = None,
        ollama_status_override: Optional[Dict[str, Any]] = None,
        async_mode: bool = False,
        step_delay_sec: float = 0.0,
    ) -> Dict[str, Any]:
        if decision not in ("confirmed", "rejected", "disputed", "unknown"):
            raise ValueError("Owner decision must be confirmed, rejected, disputed, or unknown.")
        if not actor or not str(actor).strip():
            raise ValueError("Actor name is required for an owner decision.")

        run = self.store.get_run(run_id, workspace_id=workspace_id)
        if run["status"] in ("queued", "investigating", "drafting"):
            raise WorkflowConflictError(
                f"Workflow run is currently {run['status']!r}; wait for background workers to finish before recording owner intent."
            )
        if run["status"] in ("cancelled", "branch_pushed", "draft_pr_opened", "source_verified", "deployment_verified"):
            raise WorkflowConflictError(
                f"Cannot modify owner intent while workflow run is in status {run['status']!r}; start a new workflow run for a new decision."
            )
        if int(run["revision"]) != int(expected_revision):
            raise WorkflowConflictError(f"Stale workflow revision: expected {expected_revision}, actual {run['revision']}.")

        join_summary = copy.deepcopy(run.get("join_summary") or {})
        q = join_summary.get("owner_question") or {}
        if not q:
            raise WorkflowConflictError("Owner intent requires joined investigation and source evidence.")
        if not isinstance(repair_input, str) or len(repair_input) > 150:
            raise ValueError("Invalid owner-approved repair input.")
        pinned_principal = str(principal).strip() if principal is not None and str(principal).strip() else q.get("principal")
        if pinned_principal and run["rule_id"] in SUPPORTED_WORKFLOW_RULES:
            obs_list = list(join_summary.get("obligations") or [])
            found_read_ob = False
            for ob in obs_list:
                if ob.get("id") == "preserve_approved_read":
                    ob["principal"] = pinned_principal
                    ob["principals"] = [pinned_principal]
                    ob["description"] = f"Preserve authenticated read access for approved service reader(s): {pinned_principal}."
                    found_read_ob = True
            if not found_read_ob:
                obs_list.insert(
                    1 if obs_list else 0,
                    {
                        "id": "preserve_approved_read",
                        "kind": "protected_read",
                        "principal": pinned_principal,
                        "principals": [pinned_principal],
                        "description": f"Preserve authenticated read access for approved service reader(s): {pinned_principal}.",
                        "status": "pending",
                    },
                )
            join_summary["obligations"] = obs_list
        expires_at = (datetime.now(timezone.utc) + timedelta(days=max(1, int(expiry_days)))).isoformat(timespec="seconds").replace("+00:00", "Z")
        owner_record = {
            "decision": decision,
            "actor": str(actor).strip(),
            "role": str(role or "data_owner").strip(),
            "environment": environment or q.get("environment") or "unspecified",
            "principal": principal if principal is not None else q.get("principal"),
            "resource": q.get("resource"),
            "intended_access": (intended_access or q.get("intended_access_proposed") or "private").lower(),
            "evidence_revision": run.get("source_revision"),
            "expires_at": expires_at,
            "rationale": str(rationale or "")[:500],
            "decided_at": _now_iso(),
            "repair_input": repair_input.strip(),
        }

        # Changing owner intent invalidates any earlier approval/diff artifact
        profile = execution_profile or run.get("execution_profile") or "rules_only"
        if profile not in ("rules_only", "ollama"):
            raise ValueError("Unknown execution profile.")
        run = self.store.transition_run(
            run_id,
            workspace_id=workspace_id,
            expected_revision=run["revision"],
            new_status="drafting" if decision == "confirmed" else ("awaiting_owner" if decision == "unknown" else "blocked"),
            patch_state={
                "execution_profile": profile,
                "owner_decision": owner_record,
                "worker_error": None,
                "candidate": None,
                "review_approval": None,
                "diff_artifact": None,
                "verification": None,
            },
            timeline_event={
                "event": "owner_decision_recorded",
                "detail": f"Owner {actor} recorded {decision} (intended_access={owner_record['intended_access']}).",
            },
        )

        self._trace(
            run_id,
            workspace_id,
            step_id="owner_decision",
            agent="Data Owner Gate",
            title="Record owner intent & access constraints",
            status="completed" if decision == "confirmed" else ("waiting" if decision == "unknown" else "blocked"),
            thought=(
                f"{actor} ({owner_record['role']}) recorded decision={decision} for env={owner_record['environment']}, "
                f"intended_access={owner_record['intended_access']}."
            ),
            observation=(
                f"Protected reader: {owner_record.get('principal') or 'none'}; rationale: {owner_record['rationale'] or 'none'}."
            ),
            tool="owner_intent_gate",
        )

        if decision != "confirmed":
            return run

        effective_delay = float(step_delay_sec if step_delay_sec > 0 else (0.30 if async_mode else 0.0))
        finding = run["finding_snapshot"]
        self._trace(
            run_id,
            workspace_id,
            step_id="repair_draft",
            agent="Repair Drafter",
            title=f"Synthesize Patch-IR via {profile}",
            status="in_progress",
            thought=(
                f"Minimizing HCL context via Privacy Airlock & drafting typed Patch-IR for {finding.get('rule_id')} "
                f"under profile={profile}..."
            ),
            tool="_draft_repair_candidate",
        )

        if async_mode:
            t = threading.Thread(
                target=self._execute_repair_and_verify_safe,
                kwargs={
                    "run": run,
                    "workspace_id": workspace_id,
                    "join_summary": join_summary,
                    "owner_record": owner_record,
                    "profile": profile,
                    "graph_ctx": graph_ctx,
                    "ollama_generator": ollama_generator,
                    "ollama_status_override": ollama_status_override,
                    "step_delay_sec": effective_delay,
                },
                daemon=True,
                name=f"argus-wf-draft-{run_id[:8]}",
            )
            t.start()
            return self.store.get_run(run_id, workspace_id=workspace_id)

        return self._execute_repair_and_verify(
            run=run,
            workspace_id=workspace_id,
            join_summary=join_summary,
            owner_record=owner_record,
            profile=profile,
            graph_ctx=graph_ctx,
            ollama_generator=ollama_generator,
            ollama_status_override=ollama_status_override,
            step_delay_sec=effective_delay,
        )

    def _execute_repair_and_verify_safe(self, **kwargs: Any) -> None:
        try:
            self._execute_repair_and_verify(**kwargs)
        except Exception as exc:
            run = kwargs["run"]
            ws = kwargs["workspace_id"]
            self._trace(
                run["run_id"],
                ws,
                step_id="independent_verify",
                agent="Independent Verifier",
                title="Run OPA/Rego, Terraform parse & protected-read checks",
                status="failed",
                thought=f"Repair or verification encountered an unexpected error: {exc}",
                tool="run_independent_verifier",
            )
            try:
                latest = self.store.get_run(run["run_id"], workspace_id=ws)
                if latest["status"] not in ("cancelled", "failed"):
                    self.store.transition_run(
                        run["run_id"],
                        workspace_id=ws,
                        expected_revision=latest["revision"],
                        new_status="failed",
                        patch_state={"worker_error": str(exc)},
                        timeline_event={"event": "draft_verify_failed", "detail": str(exc)},
                    )
            except Exception:
                pass

    def _execute_repair_and_verify(
        self,
        *,
        run: Dict[str, Any],
        workspace_id: str,
        join_summary: Dict[str, Any],
        owner_record: Dict[str, Any],
        profile: str,
        graph_ctx: Optional[Dict[str, Any]],
        ollama_generator: Optional[Callable[[Dict[str, Any], str], List[Dict[str, Any]]]],
        ollama_status_override: Optional[Dict[str, Any]],
        step_delay_sec: float = 0.0,
    ) -> Dict[str, Any]:
        run_id = run["run_id"]
        if step_delay_sec > 0:
            time.sleep(step_delay_sec)
        # Run Repair Worker + Independent Verifier
        finding = run["finding_snapshot"]
        investigation = run["investigation"]
        source_ownership = run["source_ownership"]

        t_draft = self.store.create_task(run_id, node_id="repair_draft", expected_run_revision=run["revision"], lease_owner=f"repair-{profile}")
        t0 = time.monotonic()

        def trace_repair(step: int, status: str, summary: str) -> None:
            self._trace(run_id, workspace_id, step_id=f"repair_model_{step}",
                        agent="Local Repair Agent", title="Choose a bounded repair",
                        status=status, thought=summary, tool="local_ollama")

        draft = _draft_repair_candidate(
            finding=finding,
            join_summary=join_summary,
            investigation=investigation,
            source_ownership=source_ownership,
            owner_decision=owner_record,
            execution_profile=profile,
            workspace_id=workspace_id,
            retrieval_registry=self.retrieval,
            ollama_generator=ollama_generator,
            ollama_status_override=ollama_status_override,
            model_trace=trace_repair,
        )
        draft_ms = round((time.monotonic() - t0) * 1000.0, 2)
        draft_summary = {
            "abstained": bool(draft.get("abstained")),
            "abstention_kind": draft.get("abstention_kind"),
            "reason": draft.get("reason"),
            "tier_used": draft.get("tier_used"),
            "generator_model": draft.get("generator_model"),
            "fallback_reason": draft.get("fallback_reason"),
            "patch_ir": draft.get("patch_ir"),
            "airlock_receipt": draft.get("airlock_receipt"),
            "rag_trace": draft.get("rag_trace"),
            "model_metadata": draft.get("model_metadata"),
            "latency_ms": draft_ms,
        }
        self.store.complete_task(
            t_draft["task_id"],
            expected_run_revision=run["revision"],
            status="unresolved" if draft.get("abstained") else "completed",
            result=draft_summary,
        )

        self._trace(
            run_id,
            workspace_id,
            step_id="repair_draft",
            agent="Repair Drafter",
            title=f"Synthesize Patch-IR via {profile}",
            status="unresolved" if draft.get("abstained") else "completed",
            thought=(
                f"Abstained ({draft.get('abstention_kind')}): {draft.get('reason')}"
                if draft.get("abstained")
                else f"Produced {len(draft.get('patch_ir') or [])} typed Patch-IR op(s) via {draft.get('tier_used')} ({draft.get('generator_model')}) in {draft_ms}ms."
            ),
            observation=(
                f"Fallback note: {draft.get('fallback_reason')}"
                if draft.get("fallback_reason")
                else "Local candidate recorded. Only structured decisions are stored."
            ),
            tool="_draft_repair_candidate",
        )
        self._trace(
            run_id,
            workspace_id,
            step_id="independent_verify",
            agent="Independent Verifier",
            title="Run OPA/Rego, Terraform parse & protected-read checks",
            status="in_progress",
            thought="Rendering exact unified diff, validating allowlisted attributes, running OPA evaluation & protected-read simulation...",
            tool="run_independent_verifier",
        )
        if step_delay_sec > 0:
            time.sleep(step_delay_sec)

        t_ver = self.store.create_task(run_id, node_id="independent_verify", expected_run_revision=run["revision"], lease_owner="independent-verifier")
        verification = run_independent_verifier(
            finding=finding,
            draft=draft,
            join_summary=join_summary,
            investigation=investigation,
            source_ownership=source_ownership,
            graph_ctx=graph_ctx,
        )
        ver_summary = {k: v for k, v in verification.items() if k != "diff_artifact"}
        self.store.complete_task(
            t_ver["task_id"],
            expected_run_revision=run["revision"],
            status="completed" if verification["passed"] else ("unresolved" if draft.get("abstained") else "rejected"),
            result=ver_summary,
        )

        diff_artifact = verification.get("diff_artifact")
        if draft.get("abstained"):
            if draft.get("abstention_kind") == "already_compliant":
                next_status = "escalated"
            elif draft.get("abstention_kind") in ("missing_authority", "owner_blocked"):
                next_status = "blocked"
            else:
                next_status = "escalated"
        elif verification["passed"]:
            next_status = "ready_for_review"
        else:
            next_status = "blocked"

        checks_passed = sum(1 for v in (verification.get("checks") or {}).values() if v is True)
        self._trace(
            run_id,
            workspace_id,
            step_id="independent_verify",
            agent="Independent Verifier",
            title="Run OPA/Rego, Terraform parse & protected-read checks",
            status="completed" if verification["passed"] else ("unresolved" if draft.get("abstained") else "failed"),
            thought=(
                f"Verification {verification.get('outcome')}: {checks_passed}/{len(verification.get('checks') or {})} deterministic check(s) passed; "
                f"eligible_for_pr={verification.get('eligible_for_pr')}."
            ),
            observation=(
                f"Frozen diff hash {(diff_artifact or {}).get('diff_hash', '')[:12]} ready for human review."
                if next_status == "ready_for_review" and diff_artifact
                else "; ".join(verification.get("reasons") or [])
            ),
            tool="run_independent_verifier",
        )

        ev_ver = self.store.add_evidence(
            run_id=run_id,
            workspace_id=workspace_id,
            kind="verification",
            source_revision=run.get("source_revision"),
            title=f"Independent Verification ({verification['outcome']})",
            summary=(
                f"Checks: {checks_passed} passed; "
                f"eligible_for_pr={verification['eligible_for_pr']}."
            ),
            data={**ver_summary, "diff_hash": (diff_artifact or {}).get("diff_hash")},
        )

        return self.store.transition_run(
            run_id,
            workspace_id=workspace_id,
            expected_revision=run["revision"],
            new_status=next_status,
            patch_state={
                "candidate": draft_summary,
                "verification": {**ver_summary, "evidence_id": ev_ver["evidence_id"]},
                "obligations": verification.get("obligations") or join_summary.get("obligations"),
                "diff_artifact": diff_artifact,
            },
            timeline_event={
                "event": "verification_completed",
                "detail": (
                    f"Candidate ready for human review (diff={diff_artifact['diff_hash'][:12]})."
                    if next_status == "ready_for_review" and diff_artifact
                    else f"Workflow held ({next_status}): {'; '.join(verification.get('reasons') or [])}"
                ),
            },
        )

    def approve_review(
        self,
        *,
        run_id: str,
        workspace_id: str,
        expected_revision: int,
        reviewer: str,
        reviewer_role: str,
        diff_hash: str,
        proposal_digest_val: str,
        destination_repo: Optional[str] = None,
    ) -> Dict[str, Any]:
        if reviewer_role not in ALLOWED_REVIEW_ROLES:
            raise PermissionError(f"Role {reviewer_role!r} is not authorized to approve PR publication.")
        run = self.store.get_run(run_id, workspace_id=workspace_id)
        if run["status"] != "ready_for_review":
            raise WorkflowConflictError(f"Run status {run['status']!r} is not eligible for review approval.")
        if int(run["revision"]) != int(expected_revision):
            raise WorkflowConflictError(f"Stale workflow revision: expected {expected_revision}, actual {run['revision']}.")
        art = run.get("diff_artifact") or {}
        if not art or art.get("diff_hash") != diff_hash or art.get("proposal_digest") != proposal_digest_val:
            raise WorkflowConflictError("Frozen diff hash or proposal digest mismatch; refresh and review the current artifact.")
        if not (run.get("verification") or {}).get("eligible_for_pr"):
            raise WorkflowConflictError("Verification gate did not mark this candidate eligible for PR publication.")

        resolved_dest = (
            f"{art['repo_owner']}/{art['repo_name']}" if art.get("repo_owner") and art.get("repo_name") else (art.get("repo_url") or "local-branch")
        )
        if destination_repo and art.get("repo_owner") and art.get("repo_name"):
            if destination_repo.strip().lower() != f"{art['repo_owner']}/{art['repo_name']}".lower():
                raise PermissionError(
                    f"Destination {destination_repo!r} does not match scanned repository {art['repo_owner']}/{art['repo_name']}."
                )
        dest = destination_repo.strip() if destination_repo else resolved_dest
        approval = {
            "reviewer": str(reviewer).strip() or "reviewer",
            "reviewer_role": reviewer_role,
            "approved_at": _now_iso(),
            "diff_hash": diff_hash,
            "proposal_digest": proposal_digest_val,
            "base_sha": art.get("base_sha"),
            "base_branch": art.get("base_branch"),
            "tracked_files": art.get("tracked_files"),
            "destination": dest,
            "revoked": False,
        }
        return self.store.transition_run(
            run_id,
            workspace_id=workspace_id,
            expected_revision=run["revision"],
            new_status="approved",
            patch_state={"review_approval": approval},
            timeline_event={
                "event": "review_approved",
                "detail": f"{approval['reviewer']} ({reviewer_role}) approved diff {diff_hash[:12]} for {dest}.",
            },
        )

    def github_base_status(self, run: Dict[str, Any], *, api_base: Optional[str] = None) -> Dict[str, Any]:
        artifact = run.get("diff_artifact") or {}
        meta = run.get("repo_meta") or {}
        repo_root = artifact.get("repo_root") or meta.get("repo_root")
        branch = artifact.get("base_branch") or meta.get("base_branch") or "main"
        pinned = artifact.get("base_sha") or meta.get("base_sha")
        approved_repo = github_repo_from_remote(artifact.get("repo_url") or meta.get("repo_url") or "")
        if not repo_root or not approved_repo or not pinned:
            raise WorkflowConflictError("A pinned GitHub source is required to check the draft PR base.")
        try:
            remote = read_publish_base(Path(repo_root), branch, api_base=api_base)
        except (RuntimeError, OSError, TimeoutError) as exc:
            raise WorkflowConflictError(str(exc)) from exc
        if (remote.get("repo_owner") or "").lower() != approved_repo[0].lower() or (
            remote.get("repo_name") or ""
        ).lower() != approved_repo[1].lower():
            raise WorkflowConflictError("The checkout remote has changed since the scan. Reconnect the approved repository.")
        return {
            "base_branch": branch,
            "pinned_sha": pinned,
            "remote_sha": remote["base_sha"],
            "matches": pinned == remote["base_sha"],
        }

    def publish_draft(
        self,
        *,
        run_id: str,
        workspace_id: str,
        expected_revision: int,
        reviewer: str,
        reviewer_role: str,
        publish_mode: str = "draft_pr",
        allowlisted_repo: Optional[str] = None,
        api_base: Optional[str] = None,
        token: Optional[str] = None,
        revoked_reviewers: Optional[set] = None,
        exports_dir: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """Dispatch approved diff to an isolated commit + local branch or real GitHub draft PR."""
        run = self.store.get_run(run_id, workspace_id=workspace_id)
        if run["status"] not in ("approved", "branch_pushed"):
            raise WorkflowConflictError(f"Run status {run['status']!r} cannot publish; approve review first.")
        if int(run["revision"]) != int(expected_revision):
            raise WorkflowConflictError(f"Stale workflow revision: expected {expected_revision}, actual {run['revision']}.")
        if reviewer_role not in ALLOWED_REVIEW_ROLES:
            raise PermissionError(f"Role {reviewer_role!r} is not permitted to dispatch publication.")
        if revoked_reviewers and reviewer in revoked_reviewers:
            raise PermissionError(f"Reviewer {reviewer!r} permission was revoked.")

        approval = run.get("review_approval") or {}
        if approval.get("revoked"):
            raise PermissionError("Recorded review approval was revoked.")
        if approval.get("reviewer") and approval.get("reviewer") != reviewer and reviewer_role != "admin":
            raise PermissionError("Dispatching reviewer does not match the approving reviewer.")

        owner_dec = run.get("owner_decision") or {}
        if owner_dec.get("decision") != "confirmed":
            raise WorkflowConflictError("Owner decision is no longer confirmed.")
        if owner_dec.get("expires_at") and owner_dec["expires_at"] <= _now_iso():
            raise WorkflowConflictError("Owner decision expired; re-confirm owner intent.")

        art = run.get("diff_artifact") or {}
        if not art or art.get("diff_hash") != approval.get("diff_hash") or art.get("proposal_digest") != approval.get("proposal_digest"):
            self.store.transition_run(
                run_id,
                workspace_id=workspace_id,
                expected_revision=run["revision"],
                new_status="stale",
                timeline_event={"event": "proposal_stale", "detail": "Diff or proposal digest changed since approval."},
            )
            raise WorkflowConflictError("Proposal changed after approval; marked stale.")

        if publish_mode == "patch_export":
            from local_engine.paths import get_exports_dir

            path = Path(exports_dir or get_exports_dir()) / f"{run_id}-{art['diff_hash'][:12]}.patch"
            raw_diff = art.get("raw_diff") or ""
            if not raw_diff or _sha256_text(raw_diff) != art["diff_hash"]:
                raise WorkflowConflictError("Frozen diff hash did not match during export.")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw_diff.encode("utf-8"))
            exp = {"patch_path": str(path)}
            return self.store.transition_run(
                run_id,
                workspace_id=workspace_id,
                expected_revision=run["revision"],
                new_status="branch_pushed",
                patch_state={"publication": {"mode": "patch_export", "patch_path": exp["patch_path"], "exported_at": _now_iso()}},
                timeline_event={"event": "patch_exported", "detail": f"Exported local patch to {exp['patch_path']}."},
            )

        repo_root_str = art.get("repo_root")
        if not repo_root_str:
            raise WorkflowConflictError("No git repository root associated with this run; use local patch export.")
        repo_root = Path(repo_root_str)
        base_branch = art.get("base_branch") or "main"
        approved_base_sha = art.get("base_sha")

        # Check destination repository allowlist & approved destination
        expected_owner = art.get("repo_owner")
        expected_repo = art.get("repo_name")
        approved_dest = str(approval.get("destination") or "").strip()
        if approved_dest and "/" in approved_dest and "://" not in approved_dest and expected_owner and expected_repo:
            if approved_dest.lower() != f"{expected_owner}/{expected_repo}".lower():
                raise PermissionError(
                    f"Approved destination {approved_dest!r} does not match repository {expected_owner}/{expected_repo}."
                )
        if allowlisted_repo:
            if "/" in allowlisted_repo:
                ao, ar = allowlisted_repo.split("/", 1)
                if (expected_owner and expected_owner.lower() != ao.lower()) or (expected_repo and expected_repo.lower() != ar.lower()):
                    raise PermissionError(f"Destination {expected_owner}/{expected_repo} does not match allowlisted repository {allowlisted_repo}.")
                if approved_dest and "/" in approved_dest and "://" not in approved_dest and approved_dest.lower() != allowlisted_repo.lower():
                    raise PermissionError(f"Approved destination {approved_dest!r} does not match allowlisted repository {allowlisted_repo}.")
                expected_owner, expected_repo = ao, ar

        if publish_mode == "draft_pr":
            self._trace(run_id, workspace_id, step_id="publish_base", agent="Scoped Publisher",
                        title="Check the live GitHub base", status="in_progress",
                        thought=f"Reading the current commit for {base_branch}.", tool="read_publish_base")
            try:
                current_base_sha = self.github_base_status(run, api_base=api_base)["remote_sha"]
            except WorkflowConflictError as exc:
                self._trace(run_id, workspace_id, step_id="publish_base", agent="Scoped Publisher",
                            title="Check the live GitHub base", status="failed", thought=str(exc),
                            tool="read_publish_base")
                raise
            matches = current_base_sha == approved_base_sha
            self._trace(run_id, workspace_id, step_id="publish_base", agent="Scoped Publisher",
                        title="Check the live GitHub base", status="completed" if matches else "blocked",
                        thought=(f"GitHub {base_branch} is at {current_base_sha[:12]}. "
                                 f"Reviewed commit is {(approved_base_sha or '')[:12]}."), tool="read_publish_base")
        else:
            current_base_sha = resolve_base_commit(repo_root, base_branch=base_branch)["base_sha"]
        if approved_base_sha and current_base_sha != approved_base_sha:
            detail = (f"Reviewed {base_branch} at {approved_base_sha[:12]}; "
                      f"{'GitHub' if publish_mode == 'draft_pr' else 'local'} base is {current_base_sha[:12]}.")
            self.store.transition_run(
                run_id,
                workspace_id=workspace_id,
                expected_revision=run["revision"],
                new_status="stale",
                timeline_event={
                    "event": "base_commit_drifted",
                    "detail": detail,
                },
            )
            raise WorkflowConflictError(f"{detail} Proposal marked stale. Scan the current destination branch and review a new diff.")

        branch = f"argus/wf-{run_id.replace('wfr-', '')[:8]}-{art['diff_hash'][:8]}"
        dispatch_key = f"{run_id}:{art['diff_hash']}:{publish_mode}"

        # Store intent to publish BEFORE contacting git remote / GitHub
        self.store.record_effect(
            run_id=run_id,
            workspace_id=workspace_id,
            dispatch_key=dispatch_key,
            kind=publish_mode,
            status="intent_recorded",
            destination={"repo": f"{expected_owner}/{expected_repo}" if expected_owner else "local", "base_branch": base_branch, "branch": branch},
            receipt={"base_sha": approved_base_sha, "diff_hash": art["diff_hash"]},
        )

        finding = run["finding_snapshot"]
        obligations = run.get("obligations") or []
        passed_checks = [o["id"] for o in obligations if o.get("status") == "pass"]
        unresolved_checks = [o["id"] for o in obligations if o.get("status") in ("unresolved", "pending")]
        title = f"ARGUS: remediate {finding['rule_id']} on {finding.get('resource_name') or finding['finding_id']}"
        body_lines = [
            f"Automated draft remediation proposed by ARGUS workflow run `{run_id}`.",
            "",
            f"- Finding: `{finding['finding_id']}` (`{finding['rule_id']}`)",
            f"- Resource: `{finding.get('resource_address') or finding.get('resource_name')}`",
            f"- Base commit: `{approved_base_sha}` (`{base_branch}`)",
            f"- Changed files: {', '.join(f'`{f}`' for f in (art.get('tracked_files') or []))}",
            f"- Approved diff SHA-256: `{art['diff_hash']}`",
            f"- Supported checks passed (modeled/source): {', '.join(passed_checks) or 'none'}",
            f"- Unresolved / pending post-deploy obligations: {', '.join(unresolved_checks) or 'none'}",
            "",
            "This PR is intentionally opened as a **draft**; live cloud closure requires merge, deployment, and a fresh provider verification read.",
        ]
        if finding["rule_id"] == "dpdp.rule6a_rds":
            body_lines.extend(["", "Existing databases require an encrypted migration or replacement review. "
                                "Review the Terraform plan, backup and recovery before applying."])
        body = "\n".join(body_lines)

        self._trace(run_id, workspace_id, step_id="publish_pr", agent="Scoped Publisher",
                    title="Publish the approved diff", status="in_progress",
                    thought="Preparing an isolated commit from the frozen diff.", tool="prepare_isolated_commit")
        commit_res = prepare_isolated_commit(
            repo_root,
            base_sha=approved_base_sha,
            patch_text=art["diff_text"],
            expected_files=art.get("tracked_files") or [],
            branch=branch,
            commit_message=f"{title}\n\n{body}",
        )
        if not commit_res.get("ok"):
            self._trace(run_id, workspace_id, step_id="publish_pr", agent="Scoped Publisher",
                        title="Publish the approved diff", status="failed",
                        thought=commit_res.get("error") or "Isolated commit preparation failed.", tool="prepare_isolated_commit")
            self.store.record_effect(
                run_id=run_id,
                workspace_id=workspace_id,
                dispatch_key=dispatch_key,
                kind=publish_mode,
                status="failed",
                destination={"branch": branch},
                receipt=commit_res,
            )
            raise WorkflowConflictError(commit_res.get("error") or "Isolated commit preparation failed.")

        push = publish_mode == "draft_pr"
        if push:
            self._trace(run_id, workspace_id, step_id="publish_pr", agent="Scoped Publisher",
                        title="Publish the approved diff", status="in_progress",
                        thought=f"Pushing {branch} and checking GitHub for the draft PR.", tool="push_and_open_draft_pr")
        pr_res = push_and_open_draft_pr(
            repo_root,
            branch=branch,
            commit=commit_res["commit"],
            base_branch=base_branch,
            base_sha=approved_base_sha,
            title=title,
            body=body,
            expected_files=commit_res["files"],
            api_base=api_base,
            token=token,
            push=push,
            create_pr=push,
            expected_owner=expected_owner,
            expected_repo=expected_repo,
        )

        if pr_res.get("ok") and pr_res.get("pr_url"):
            eff_status = "reconciled" if pr_res.get("reconciled") else "completed"
            next_status = "draft_pr_opened"
        elif pr_res.get("branch_pushed"):
            eff_status = "delivery_uncertain" if pr_res.get("delivery_uncertain") else "branch_pushed"
            next_status = "branch_pushed"
        elif not push and pr_res.get("ok"):
            eff_status = "completed"
            next_status = "branch_pushed"
        else:
            eff_status = "failed"
            self._trace(run_id, workspace_id, step_id="publish_pr", agent="Scoped Publisher",
                        title="Publish the approved diff", status="failed",
                        thought=pr_res.get("error") or "Publication failed.", tool="push_and_open_draft_pr")
            self.store.record_effect(
                run_id=run_id,
                workspace_id=workspace_id,
                dispatch_key=dispatch_key,
                kind=publish_mode,
                status=eff_status,
                destination={"branch": branch},
                receipt={k: v for k, v in pr_res.items() if k != "token_source"},
            )
            raise WorkflowConflictError(pr_res.get("error") or "Publication failed.")

        pub_receipt = {
            "mode": publish_mode,
            "repo_owner": pr_res.get("repo_owner"),
            "repo_name": pr_res.get("repo_name"),
            "base_branch": base_branch,
            "base_sha": approved_base_sha,
            "branch": branch,
            "commit_sha": commit_res["commit"],
            "pushed": bool(pr_res.get("pushed")),
            "branch_pushed": bool(pr_res.get("branch_pushed")),
            "pr_number": pr_res.get("pr_number"),
            "pr_url": pr_res.get("pr_url"),
            "compare_url": pr_res.get("compare_url"),
            "draft": bool(pr_res.get("draft")),
            "changed_files": pr_res.get("changed_files"),
            "reconciled": bool(pr_res.get("reconciled")),
            "delivery_uncertain": bool(pr_res.get("delivery_uncertain")),
            "error": pr_res.get("error"),
            "published_at": _now_iso(),
        }
        self.store.record_effect(
            run_id=run_id,
            workspace_id=workspace_id,
            dispatch_key=dispatch_key,
            kind=publish_mode,
            status=eff_status,
            destination={"repo": f"{pr_res.get('repo_owner')}/{pr_res.get('repo_name')}", "branch": branch, "base_branch": base_branch},
            receipt=pub_receipt,
        )
        try:
            self.store.transition_run(
                run_id,
                workspace_id=workspace_id,
                expected_revision=run["revision"],
                new_status=next_status,
                patch_state={"publication": pub_receipt},
                timeline_event={
                    "event": next_status,
                    "detail": pr_res.get("message") or pr_res.get("error") or f"Branch {branch} created.",
                },
            )
            self._trace(
                run_id,
                workspace_id,
                step_id="publish_pr",
                agent="Scoped Publisher",
                title="Publish the approved diff",
                status="unresolved" if pub_receipt["error"] else "completed",
                thought=(
                    f"Created isolated commit {commit_res['commit'][:12]} on {branch} and opened draft PR #{pr_res.get('pr_number')}."
                    if pr_res.get("pr_url")
                    else pub_receipt["error"] or f"Prepared branch {branch} at commit {commit_res['commit'][:12]}."
                ),
                observation=pr_res.get("pr_url") or pr_res.get("message") or f"branch={branch}",
                tool="push_and_open_draft_pr",
            )
            return self.store.get_run(run_id, workspace_id=workspace_id)
        except WorkflowConflictError:
            latest = self.store.get_run(run_id, workspace_id=workspace_id)
            if latest.get("status") == "cancelled":
                self.store.record_effect(
                    run_id=run_id,
                    workspace_id=workspace_id,
                    dispatch_key=dispatch_key,
                    kind=publish_mode,
                    status="completed_after_cancel",
                    destination={"repo": f"{pr_res.get('repo_owner')}/{pr_res.get('repo_name')}", "branch": branch, "base_branch": base_branch},
                    receipt=pub_receipt,
                )
                self.store.transition_run(
                    run_id,
                    workspace_id=workspace_id,
                    expected_revision=latest["revision"],
                    new_status="cancelled",
                    patch_state={"publication": {**pub_receipt, "completed_after_cancel": True}},
                    timeline_event={
                        "event": "effect_completed_after_cancel",
                        "detail": (
                            f"Remote publication ({pr_res.get('pr_url') or branch}) completed after run cancellation; "
                            "receipt recorded for operator reconciliation."
                        ),
                    },
                )
                raise WorkflowConflictError(
                    "Run was cancelled while publication was in flight; late remote receipt recorded and surfaced on the run."
                )
            raise

    def verify_source_commit(
        self,
        *,
        run_id: str,
        workspace_id: str,
        expected_revision: int,
        repo_source: Optional[str] = None,
        subpath: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Independently clone the PR branch commit into a clean checkout and re-scan it."""
        run = self.store.get_run(run_id, workspace_id=workspace_id)
        if run["status"] not in ("draft_pr_opened", "branch_pushed", "source_verified"):
            raise WorkflowConflictError(f"Run status {run['status']!r} has no published branch/PR to re-scan.")
        if int(run["revision"]) != int(expected_revision):
            raise WorkflowConflictError(f"Stale workflow revision: expected {expected_revision}, actual {run['revision']}.")

        pub = run.get("publication") or {}
        art = run.get("diff_artifact") or {}
        finding = run["finding_snapshot"]
        if repo_source:
            source = repo_source
        elif pub.get("pushed"):
            source = art.get("repo_url") or art.get("repo_root")
        else:
            source = art.get("repo_root") or art.get("repo_url")
        if not source:
            raise WorkflowConflictError("No repository source available to re-scan the PR branch.")

        rescan_res = verify_pr_branch_source_rescan(
            str(source),
            branch=pub["branch"],
            expected_commit=pub["commit_sha"],
            target_rule_id=finding["rule_id"],
            target_resource_name=str(finding.get("resource_name") or ""),
            target_resource_address=finding.get("resource_address"),
            subpath=subpath,
            **({"target_source_rel_path": (art.get("tracked_files") or [""])[0]}
               if finding["rule_id"] in workflow_repairs.OPERATIONS else {}),
        )
        ev = self.store.add_evidence(
            run_id=run_id,
            workspace_id=workspace_id,
            kind="source_rescan",
            source_revision=rescan_res.get("commit_sha"),
            title=f"Independent PR Branch Re-scan ({pub['branch']})",
            summary=(
                f"Targeted finding removed={rescan_res.get('targeted_finding_removed')} "
                f"at commit {(rescan_res.get('commit_sha') or '')[:12]}."
            ),
            data=rescan_res,
        )
        closure = dict(run.get("closure") or {})
        closure["source_verified"] = bool(rescan_res.get("verified"))
        closure["source_verification"] = {**rescan_res, "evidence_id": ev["evidence_id"]}
        closure.setdefault("deployment_verified", False)
        closure.setdefault("deployment_state", "pending_live_verification")

        next_status = "source_verified" if rescan_res.get("verified") else run["status"]
        self._trace(
            run_id,
            workspace_id,
            step_id="verify_source",
            agent="Source Re-Verifier",
            title="Clone PR branch cleanly & re-scan target commit",
            status="completed" if rescan_res.get("verified") else "failed",
            thought=(
                f"Cloned {pub['branch']} cleanly and scanned {rescan_res.get('resources_scanned', 0)} resource(s) via OPA."
            ),
            observation=(
                f"Confirmed targeted rule {finding['rule_id']} removed at {pub['commit_sha'][:12]}."
                if rescan_res.get("verified")
                else (rescan_res.get("error") or "Targeted finding still present.")
            ),
            tool="verify_pr_branch_source_rescan",
        )
        return self.store.transition_run(
            run_id,
            workspace_id=workspace_id,
            expected_revision=run["revision"],
            new_status=next_status,
            patch_state={"closure": closure},
            timeline_event={
                "event": "source_verified" if rescan_res.get("verified") else "source_recheck_failed",
                "detail": (
                    f"Clean-checkout re-scan of {pub['branch']} ({pub['commit_sha'][:12]}) confirmed targeted finding removed; "
                    "live deployment verification remains separate and pending."
                    if rescan_res.get("verified")
                    else (rescan_res.get("error") or "Source re-scan still reported the finding.")
                ),
            },
        )

    def sync_pr_status(
        self,
        *,
        run_id: str,
        workspace_id: str,
        api_base: Optional[str] = None,
        token: Optional[str] = None,
        repo_source: Optional[str] = None,
        subpath: Optional[str] = None,
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """Check GitHub PR state; if merged onto base branch, verify base branch cleanly and mark closure."""
        run = self.store.get_run(run_id, workspace_id=workspace_id)
        pub = run.get("publication") or {}
        art = run.get("diff_artifact") or {}
        finding = run["finding_snapshot"]
        owner = pub.get("repo_owner") or art.get("repo_owner")
        repo = pub.get("repo_name") or art.get("repo_name")
        pr_number = pub.get("pr_number")
        if not owner or not repo or not pr_number:
            raise WorkflowConflictError("No GitHub pull request number is associated with this workflow run.")

        pr_status = fetch_pr_status(str(owner), str(repo), int(pr_number), api_base=api_base, token=token)
        if not pr_status.get("ok"):
            self._trace(
                run_id,
                workspace_id,
                step_id="sync_pr",
                agent="PR Merge Verifier",
                title=f"Sync GitHub PR #{pr_number} merge status",
                status="unresolved",
                thought=f"Could not query {owner}/{repo}#{pr_number}: {pr_status.get('error')}",
                tool="fetch_pr_status",
            )
            return self.store.get_run(run_id, workspace_id=workspace_id), pr_status

        updated_pub = dict(pub)
        updated_pub.update(
            {
                "state": pr_status.get("state"),
                "draft": bool(pr_status.get("draft")),
                "merged": bool(pr_status.get("merged")),
                "merge_commit_sha": pr_status.get("merge_commit_sha"),
                "merged_at": pr_status.get("merged_at"),
                "merged_by": pr_status.get("merged_by"),
                "last_synced_at": pr_status.get("checked_at"),
            }
        )
        closure = dict(run.get("closure") or {})
        merged = bool(pr_status.get("merged"))
        rescan_res: Optional[Dict[str, Any]] = None

        if merged:
            self._trace(
                run_id,
                workspace_id,
                step_id="sync_pr",
                agent="PR Merge Verifier",
                title=f"Sync GitHub PR #{pr_number} merge status",
                status="in_progress",
                thought=(
                    f"PR #{pr_number} merged by {pr_status.get('merged_by') or 'maintainer'} onto "
                    f"{pr_status.get('base_ref') or pub.get('base_branch') or 'main'}; rescanning base branch cleanly..."
                ),
                tool="verify_pr_branch_source_rescan",
            )
            source = repo_source or art.get("repo_url") or art.get("repo_root")
            target_branch = pr_status.get("base_ref") or pub.get("base_branch") or "main"
            if source:
                rescan_res = verify_pr_branch_source_rescan(
                    str(source),
                    branch=str(target_branch),
                    expected_commit="",
                    target_rule_id=finding["rule_id"],
                    target_resource_name=str(finding.get("resource_name") or ""),
                    target_resource_address=finding.get("resource_address"),
                    subpath=subpath,
                    **({"target_source_rel_path": (art.get("tracked_files") or [""])[0]}
                       if finding["rule_id"] in workflow_repairs.OPERATIONS else {}),
                )
                ev = self.store.add_evidence(
                    run_id=run_id,
                    workspace_id=workspace_id,
                    kind="source_rescan",
                    source_revision=rescan_res.get("commit_sha") or pr_status.get("merge_commit_sha"),
                    title=f"Post-Merge Base Branch Re-scan ({target_branch})",
                    summary=(
                        f"PR #{pr_number} merged; targeted finding removed={rescan_res.get('targeted_finding_removed')} "
                        f"at commit {(rescan_res.get('commit_sha') or '')[:12]}."
                    ),
                    data=rescan_res,
                )
                closure["pr_merged"] = True
                closure["merged_at"] = pr_status.get("merged_at")
                closure["merge_commit_sha"] = pr_status.get("merge_commit_sha")
                closure["merged_by"] = pr_status.get("merged_by")
                closure["merged_base_verification"] = {**rescan_res, "evidence_id": ev["evidence_id"]}
                if rescan_res.get("verified"):
                    closure["source_verified"] = True
            else:
                closure["pr_merged"] = True
                closure["merged_at"] = pr_status.get("merged_at")
                closure["merge_commit_sha"] = pr_status.get("merge_commit_sha")
                closure["merged_by"] = pr_status.get("merged_by")

        self._trace(
            run_id,
            workspace_id,
            step_id="sync_pr",
            agent="PR Merge Verifier",
            title=f"Sync GitHub PR #{pr_number} merge status",
            status="completed" if merged else "waiting",
            thought=(
                f"PR #{pr_number} is merged onto {pr_status.get('base_ref') or pub.get('base_branch') or 'main'}"
                + (f" and base rescan passed (finding removed={rescan_res.get('targeted_finding_removed')})." if rescan_res else ".")
                if merged
                else f"PR #{pr_number} state={pr_status.get('state')} draft={pr_status.get('draft')}; awaiting maintainer merge."
            ),
            observation=(
                f"Merge commit: {(pr_status.get('merge_commit_sha') or '')[:12]}"
                if merged
                else f"PR URL: {pr_status.get('pr_url') or pub.get('pr_url')}"
            ),
            tool="fetch_pr_status",
        )

        changed = (
            bool(pub.get("merged")) != merged
            or bool(pub.get("draft")) != bool(pr_status.get("draft"))
            or pub.get("state") != pr_status.get("state")
            or bool((run.get("closure") or {}).get("pr_merged")) != bool(closure.get("pr_merged"))
        )
        if not changed:
            return self.store.get_run(run_id, workspace_id=workspace_id), {**pr_status, "rescan": rescan_res}

        next_status = run["status"]
        if merged and (rescan_res is None or rescan_res.get("verified")):
            next_status = "deployment_verified" if run["status"] == "deployment_verified" else "source_verified"

        updated = self.store.transition_run(
            run_id,
            workspace_id=workspace_id,
            expected_revision=run["revision"],
            new_status=next_status,
            patch_state={"publication": updated_pub, "closure": closure},
            timeline_event={
                "event": "pr_merged_verified" if merged else "pr_status_synced",
                "detail": (
                    f"GitHub PR #{pr_number} merged onto {pr_status.get('base_ref') or 'main'}; post-merge base scan confirmed fix."
                    if merged
                    else f"Synced PR #{pr_number}: state={pr_status.get('state')}, draft={pr_status.get('draft')}."
                ),
            },
        )
        return updated, {**pr_status, "rescan": rescan_res}

    def verify_deployment(
        self,
        *,
        run_id: str,
        workspace_id: str,
        expected_revision: int,
        deployed_commit: Optional[str] = None,
        provider_read: Optional[Dict[str, Any]] = None,
        simulated: bool = False,
        actor: str = "operator",
    ) -> Dict[str, Any]:
        """Record live deployment evidence or an explicitly labeled simulated merge/deploy replay."""
        run = self.store.get_run(run_id, workspace_id=workspace_id)
        if int(run["revision"]) != int(expected_revision):
            raise WorkflowConflictError(f"Stale workflow revision: expected {expected_revision}, actual {run['revision']}.")
        pub = run.get("publication") or {}
        closure = dict(run.get("closure") or {})
        read = dict(provider_read or {})

        # Verify S3 PAB provider read flags when provided
        flags_ok = all(read.get(k) is True for k in s3_contract.FLAGS)
        commit_match = (
            not deployed_commit
            or deployed_commit == pub.get("commit_sha")
            or bool(pub.get("merge_commit_sha") and deployed_commit == pub.get("merge_commit_sha"))
        )

        if not commit_match:
            closure["deployment_verified"] = False
            closure["deployment_state"] = "reopened"
            closure["deployment_receipt"] = {
                "simulated": bool(simulated),
                "actor": actor,
                "deployed_commit": deployed_commit,
                "expected_commit": pub.get("commit_sha"),
                "verified_at": _now_iso(),
                "reason": "Deployed commit does not match reviewed PR commit.",
            }
            return self.store.transition_run(
                run_id,
                workspace_id=workspace_id,
                expected_revision=run["revision"],
                new_status="blocked",
                patch_state={"closure": closure},
                timeline_event={"event": "deployment_mismatch", "detail": closure["deployment_receipt"]["reason"]},
            )

        if flags_ok:
            obligations = [
                dict(o, status="pass", basis=("simulated_replay" if simulated else "live_provider_read"))
                if o.get("id") == "deployment_continuity"
                else o
                for o in (run.get("obligations") or [])
            ]
            closure["deployment_verified"] = True
            closure["deployment_state"] = "deployment_verified_simulated" if simulated else "deployment_verified"
            closure["deployment_receipt"] = {
                "simulated": bool(simulated),
                "actor": actor,
                "deployed_commit": deployed_commit or pub.get("commit_sha"),
                "read": s3_contract.READ,
                "flags": {k: bool(read.get(k)) for k in s3_contract.FLAGS},
                "verified_at": _now_iso(),
            }
            res = self.store.transition_run(
                run_id,
                workspace_id=workspace_id,
                expected_revision=run["revision"],
                new_status="deployment_verified",
                patch_state={"closure": closure, "obligations": obligations},
                timeline_event={
                    "event": "deployment_verified",
                    "detail": (
                        "Simulated deployment verification receipt recorded (replay only)."
                        if simulated
                        else "Authorized live deployment verification confirmed via fresh provider read."
                    ),
                },
            )
            self._trace(
                run_id,
                workspace_id,
                step_id="verify_deployment",
                agent="Deployment Verifier",
                title="Verify live deployment continuity & provider read",
                status="completed",
                thought=(
                    f"{'Simulated replay' if simulated else 'Fresh provider read'} verified all 4 S3 Public Access Block flags on commit {(deployed_commit or pub.get('commit_sha') or '')[:12]}."
                ),
                observation=f"deployment_state={closure['deployment_state']}",
                tool="aws:s3:GetPublicAccessBlock" if not simulated else "simulated_replay",
            )
            return res

        # Failed provider read -> reopen
        closure["deployment_verified"] = False
        closure["deployment_state"] = "reopened_failed_read"
        closure["deployment_receipt"] = {
            "simulated": bool(simulated),
            "actor": actor,
            "deployed_commit": deployed_commit or pub.get("commit_sha"),
            "flags": read,
            "verified_at": _now_iso(),
            "reason": "Fresh provider read showed missing Public Access Block flags; case reopened.",
        }
        return self.store.transition_run(
            run_id,
            workspace_id=workspace_id,
            expected_revision=run["revision"],
            new_status="blocked",
            patch_state={"closure": closure},
            timeline_event={"event": "deployment_reopened", "detail": closure["deployment_receipt"]["reason"]},
        )

    def cancel_run(
        self,
        *,
        run_id: str,
        workspace_id: str,
        expected_revision: int,
        actor: str,
        reason: str = "Cancelled by operator",
    ) -> Dict[str, Any]:
        return self.store.transition_run(
            run_id,
            workspace_id=workspace_id,
            expected_revision=expected_revision,
            new_status="cancelled",
            patch_state={"cancelled_by": actor, "cancel_reason": reason, "cancelled_at": _now_iso()},
            timeline_event={"event": "run_cancelled", "detail": f"Cancelled by {actor}: {reason}"},
        )
