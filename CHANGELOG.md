# Changelog

All notable changes to ARGUS. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased] — production-readiness branch

### Changed — behaviour
- **Approval no longer counts as a fix.** Approving, exporting a patch or opening a pull request keeps a finding
  open ("Approved, awaiting verification"); compliance still counts it. Only a re-scan of the same target that
  covered the resource marks it **Verified**.
- Re-scans verify only with coverage; a resource the re-scan could not read stays open as "not re-checked". A
  re-scan request can no longer carry decisions to a different target.
- `open-pr` reports `BRANCH_CREATED` instead of `PR_OPENED` when no pull request was created.
- Re-drafting a finding (`/api/findings/{id}/remediate`) resets its review and records a `redrafted` audit entry.
- The local agent starts with an empty workspace and never shows the fictional sample; pages show loading,
  "No scan yet", errors, or retained results labelled with their scan time. Sample-only routes return
  `403 SAMPLE_ONLY` in the agent.
- The planner shows the joint improvement first and each fix's leave-one-out share, labelled *modeled exposure*.
- The dashboard's fonts are self-hosted, so the local agent makes no third-party requests; their SIL Open
  Font License files ship in `dashboard/public/fonts/licenses/`. The typefaces are unchanged.
- `/api/health` reports `data_handling` and `remote_model_tier_enabled` instead of `zero_data_egress_enforced`.

### Added
- Structured scan coverage (account, region, collector, control) with a coverage table in Inventory.
- Evidence labels: S3 configured vs effective exposure; Lambda URL exposure needs resource-policy evidence;
  network reachability levels; CloudTrail and GuardDuty scope; RDS encryption stays in human review.
- Scanner-role CloudFormation templates (single account and StackSet) and policy JSON, now tracked in git, with an
  explicit 37-action allowlist, data-plane Deny, ArnLike + ExternalId trust and 1-hour sessions; cfn-guard rules
  and rule tests.
- Audit log checkpoint and verify endpoints (`/api/audit-log/checkpoint`, `/api/audit-log/verify`); the audit ZIP
  now carries the raw log, a checkpoint, scan coverage, a README and a standalone `verify_audit_chain.py`;
  exports, patch exports and pull requests are logged.
- Browser end-to-end tests (Playwright): local start, agent disconnect, preview→agent switch, approval stays open.
- `tests/test_readme_walkthrough.py`: the README walkthrough as a test.
- CI: pinned and checksum-verified OPA and cfn-guard, `ARGUS_REQUIRE_OPA`, API/scanner/pipeline tests,
  CloudFormation checks, dashboard typecheck and build, browser E2E job; pinned `requirements-ci.txt`.
- CI passes on GitHub's Linux runners. The first runs exposed three test-environment problems, now fixed: API tests
  get a stand-in page when the dashboard is not built; the packaging smoke test and OPA moved to the e2e job; the
  remediation tests cover LF and CRLF on every platform instead of assuming a Windows checkout.
- CI reports each failing test as an annotation on the run (`tools/ci/junit_annotations.py`).
- Documentation: product overview, system architecture, API reference, integration matrix, user guide with
  troubleshooting, deployment, testing, security review, feature matrix, known issues, technical decisions,
  production readiness report, model-management proposal, and a generated Word document.

### Security
- Hosted preview: `/api/tenant/connect` no longer stores visitor-typed account IDs or role ARNs in shared state.
- Request bodies are size-capped (64 KiB preview, 64 MiB agent) and refused unread when too large.
- Ollama endpoints for model pull and start must be on this machine.
- Unknown `/api/*` GET paths return a JSON 404; unexpected exceptions return a JSON 500 instead of dropping the
  connection.
- Neo4j (research only) binds to loopback and requires a password; no default passwords remain.
- The EC2 deploy script verifies the SSH host key against a pinned file.

### Removed
- Event and judging framing, unverifiable claims ("certified", "guarantees", "zero-egress certified",
  "cryptographic proof"), fixed demo counts and a fabricated default role ARN from user-facing copy.
- `docs/assets/pipeline_status.png`, an outdated research-phase tracker that no document used.
- The unused `VITE_USE_MOCK_DATA`, `AWS_SCANNER_IDENTITY_ARN` and `T2_REMOTE_LLM_ENABLED` from `.env.example`
  (the remote tier switch is `ARGUS_T2_ENABLED`).

## Earlier

`v2.0.0` was the first Windows desktop release (see `releases/manifest.json`). Work merged to `main` after it and
before this branch — including the local-agent session token and Host checks, plan-JSON and multi-account
scanning, and the Phase 7 remediation pipeline (T0–T3, compiler, verification gate, trust layer) — is recorded in
the git history and in `docs/PHASE7_RESULTS.md`; it ships in the next release together with the changes above.
