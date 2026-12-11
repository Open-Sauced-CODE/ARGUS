# Execution tracker

Single source of truth for the production-readiness work. Update a row whenever its status changes.
Lifecycle: `PENDING → ANALYSING → IMPLEMENTING → TESTING → FIXING → VERIFIED → COMPLETE`.

- Branch: `release/production-readiness` (cut from `main` at `3c2465a`). Nothing is merged to `main` without review.
- Baseline: `main` = `origin/main` = `3c2465a` (Phase 6 closed upstream by the M2 owner: Path B, M2 not certified, autonomy off).

## How to resume

1. `git checkout release/production-readiness && git status`
2. Read the first row in this file whose status is not `COMPLETE`.
3. Run the commands in "Verification commands" to confirm the current state before changing anything.

## Verification commands

| What | Command (repo root unless noted) |
|---|---|
| Python tests (offline) | `OPA_BIN=<path to opa> python -m pytest tests risk/tests privacy/tests prioritize/tests -q` |
| Policy tests | `opa test policy/ -v` |
| Dashboard typecheck | `cd dashboard && npx tsc --noEmit` |
| Dashboard build | `cd dashboard && npx vite build` |
| E2E (local agent) | `python -m pytest tests/e2e -q` (needs Playwright + a browser) |
| CloudFormation | `cfn-lint deploy/aws/*.yaml` and `cfn-guard validate -d deploy/aws -r deploy/aws/rules` |

## Tasks

| ID | Task | Pri | Depends on | Acceptance criteria | Status | Evidence |
|---|---|---|---|---|---|---|
| A-01 | Repository audit, feature matrix, integration matrix | P0 | — | `PROJECT_AUDIT.md`, `FEATURE_MATRIX.md`, `docs/api/INTEGRATION_MATRIX.md` reflect the code, not the README | COMPLETE | `docs/engineering/PROJECT_AUDIT.md`, `FEATURE_MATRIX.md`, `docs/api/INTEGRATION_MATRIX.md`, `docs/api/API_REFERENCE.md` (53 routes) |
| E-01 | Approval keeps the finding open | P0 | — | Approve response says "Approved, awaiting verification"; status stays APPROVED; export and PR leave the finding open | COMPLETE | `tests/test_scan_jobs_api.py`, E2E `test_approval_keeps_finding_open`; `BRANCH_CREATED` when no PR is opened |
| E-02 | Compliance counts every finding still present in a scan as open | P0 | E-01 | Backend `recalculate`, pipeline summary, saved-state load and dashboard recompute all agree; only re-scan-confirmed fixes raise the score | COMPLETE | `tests/test_scan_jobs_api.py` (re-scan tests), `tests/test_readme_walkthrough.py`; Compliance page counts approved-open |
| E-03 | Structured scan coverage | P0 | — | AWS scans record account / region / collector / control states (complete, partial, unreadable, out of scope); S3 read errors become "unknown", not failing values; IaC scans record per-file parse state | COMPLETE | `local_engine/coverage.py`; `tests/test_coverage_and_evidence.py`, `tests/test_aws_scanner_stubbed.py` |
| E-04 | Re-scan verifies only with coverage | P0 | E-03 | A fix is VERIFIED only after a successful re-scan of the same target that covered the resource and control; otherwise the finding stays open as "not re-checked"; the re-scan flag cannot carry decisions to a different target | COMPLETE | `tests/test_scan_jobs_api.py::test_rescan_without_coverage_never_verifies` and neighbours; walkthrough re-scan verifies 1 fix |
| E-05 | Three meanings of "verified" | P1 | E-04 | API and UI separate gate-checked candidate, validated patch, and re-scan-confirmed fix | COMPLETE | `lifecycle.verification` {gate, patch, rescan} in `/api/findings` |
| D-01 | API client surfaces local errors on both paths | P0 | — | Same-origin agent (`base ''`) and remote agent URL both throw; no sample fallback in local mode | COMPLETE | `dashboard/src/api/index.ts`; E2E `test_agent_disconnect_shows_error` |
| D-02 | No sample data in local views | P0 | D-01 | Agent starts with an empty workspace; pages show loading / "No scan yet" / error with retained results labelled by scan time | COMPLETE | E2E `test_local_start_shows_no_sample_data`; sample-only routes return `403 SAMPLE_ONLY` |
| D-03 | Verify local start, agent disconnect, showcase→local switch | P0 | D-02 | Playwright runs prove no sample findings appear in local mode in all three cases; showcase keeps its sample data | COMPLETE | `tests/e2e/test_dashboard_e2e.py`: 4/4 pass (Edge) |
| C-01 | CI runs the real workflow | P0 | E-04, D-02 | Job with pinned OPA (fails if missing); verifier, pipeline, API and re-scan tests; dashboard typecheck + build; no AWS, Ollama or GPU | VERIFIED | `.github/workflows/tests.yml` (python, opa, cfn, dashboard, e2e jobs); all commands pass locally; first GitHub run pending (K-11) |
| W-01 | Ship the scanner-role CloudFormation templates | P0 | — | Templates tracked in git; explicit allowlist; scoped trust with ExternalId; 1-hour sessions; cfn-lint and cfn-guard pass; tests cover setup endpoint | COMPLETE | `deploy/aws/*`; cfn-lint clean, cfn-guard pass; `tests/test_scanner_role_templates.py` |
| P-01 | Planner attribution | P1 | — | Joint improvement shown first; per-fix value is leave-one-out; labelled "modeled exposure" | COMPLETE | Plan page joint improvement + leave-one-out share, labelled modeled exposure |
| V-01 | Evidence labels | P1 | E-03 | S3 configured controls vs effective exposure; Lambda URL needs resource-policy evidence; reachability labels; RDS encryption stays in human review; CloudTrail / GuardDuty scope recorded | COMPLETE | `aws_scanner.py` evidence labels; `tests/test_coverage_and_evidence.py`, `tests/test_aws_scanner_stubbed.py` |
| S-01 | Showcase and dev hardening | P1 | — | Neo4j bound to loopback with a required password; deploy script verifies host keys | COMPLETE | `docker-compose.yml` loopback + required password; `packaging/deploy_ec2.ps1` pinned host key (not run) |
| S-02 | Security review | P1 | — | `docs/security/SECURITY_REVIEW.md` with findings and fixes; regression tests for fixed items | COMPLETE | `docs/security/SECURITY_REVIEW.md` SR-01..SR-09; regression tests in `tests/test_backend_api.py`, `tests/test_audit_chain.py` |
| S-03 | Audit log export with verifiable checkpoint | P2 | — | Export carries chain head hash + verification command | COMPLETE | `/api/audit-log/checkpoint`, `/api/audit-log/verify`; audit ZIP with `verify_audit_chain.py`; `tests/test_audit_chain.py` |
| H-01 | Remove hackathon / judge / over-claim content | P1 | A-01 | No user-facing hackathon framing or unverifiable claims; visual identity unchanged | COMPLETE | README, dashboard copy, SECURITY.md, assets regenerated; visual identity unchanged. LICENSE text left as is (legal document; see K-01) |
| T-01 | Playwright E2E suite in the repo | P1 | D-02, E-04 | Core journeys automated: first run, scan, approve stays open, re-scan verifies, error recovery | COMPLETE | `tests/e2e/`, CI `e2e` job |
| R-01 | README status table and reproducible walkthrough | P1 | E-04 | Walkthrough commands run as written and produce the stated results | COMPLETE | README walkthrough executed by `tests/test_readme_walkthrough.py` |
| DOC-01 | Documentation tree | P1 | most above | `docs/{product,architecture,api,guides,deployment,engineering,testing,security,release}` | COMPLETE | `docs/README.md` index |
| DOC-02 | Word document + generator | P1 | DOC-01 | `docs/Product_and_Technical_Documentation.docx` built by a script in the repo | COMPLETE | `tools/docs/build_product_docx.py` (built in CI); `docs/Product_and_Technical_Documentation.docx`, 58 pages, checked as PDF through Microsoft Word |
| REL-01 | Production readiness report (P0–P3) | P1 | all | `docs/release/PRODUCTION_READINESS_REPORT.md` | COMPLETE | `docs/release/PRODUCTION_READINESS_REPORT.md` |
| AI-01 | Stage 2: model management proposal | P1 | — | `docs/ai/MODEL_MANAGEMENT_PROPOSAL.md`; nothing implemented before approval | VERIFIED | `docs/ai/MODEL_MANAGEMENT_PROPOSAL.md`; figures checked against `ml/train_m1/eval/results_grid.md`; **awaiting owner approval, nothing implemented** |
| G-01 | Commits and push | P0 | all | Conventional commits on the release branch, pushed; no force-push; `main` untouched | COMPLETE | Conventional commits on `release/production-readiness`, pushed without force; `main` untouched. Not committed: the Stage 2 base-model list in `local_engine/ollama_manager.py` (TD-17) and the team's paper, poster and report files |

## Notes carried from earlier work

- Phase 6 close-out is done upstream (`phase6-complete` tag). No agent action needed.
- An uncommitted base-model fallback (`qwen3.5:4b` and similar) exists in `local_engine/ollama_manager.py` from an earlier explicit request. Under the Stage 2 boundary it is documented as an open decision in AI-01 and is not extended.
- The paper author edit (`docs/paper/source/build_paper.py`, TODO email lines) was interrupted by the user and is not part of this work.


## Enterprise decision draft, 10 December 2026

The earlier tracker covers the production-readiness baseline at 052da14. The checklist below covers the additional enterprise roadmap, DSPM D1–D5 and dormant/runtime A0–A6 and B0–B11. A checked box requires evidence for the stated scope.

| Package | Acceptance evidence still required for the whole package |
| --- | --- |
| [ ] P0 baseline and sponsor scope | Fresh test record, threat model and source-rights ledger, signed scope, named owner and agreed budget. |
| [ ] P1 identity, disclosure and verification | Stable identity across rescans and migrations, rule-bound disclosure and edits, preserved application access, approval expiry, exact provider plan and deployment attribution. Compare current ARGUS, manual allowlist and shared contract. |
| [ ] P2 D1 inventory | Compare scoped S3 inventory against independent AWS inventory. Exercise pagination, inaccessible regions, replicas and access points. |
| [ ] P2 D2 classification | Validate redacted classification imports, provenance, conflicts, coverage and expiry. Measure recall and precision on independently labelled data. |
| [ ] P2 D3 effective access | Resolve the applicable resource, identity, ACL, KMS and access-point policies. Record observed use and approved exceptions. Demonstrate protected access surviving a real change. |
| [ ] P2 D4 controls | Version the six control families, implement missing-evidence outcomes, test ownership, rank safe changes, obtain a provider plan, deploy through a customer executor and independently rescan. |
| [ ] D5 broader stores | Check RDS and Aurora snapshot inventory, classification, shares, source/copy evidence and coverage in staging. Additional connectors depend on sponsor demand. |
| [ ] P3 retrieval and public sources | Rights-cleared source registry, staged updates, withdrawal, scoped retrieval, grounded citations, adversarial and isolation cases, sealed benchmark against exact lookup and frozen model. |
| [ ] P3 models | Origin-level deduplication, independent labels and blind evaluation. The owner must approve model/runtime changes. Historical M2 evidence is insufficient for autonomy. |
| [ ] P4 A0–A1 | Separate telemetry permissions, dated prices, attachment history, observation windows, dependencies, holds and schedules. |
| [ ] P4 A2–A3 | Family-specific review decisions, protected decoys, policy checks, threshold evaluation and precision/recall. |
| [ ] P4 A4–A6 | Dated owner decisions, change requests, interruption and recovery tests, dashboard, independently measured savings. |
| [ ] P4 B0–B2 | Scoped event transport, durable observations and follow-up jobs, deduplication/revisions, reconciliation after outage. |
| [ ] P4 B3–B5 | Alert, flow and data-event coverage, asset correlation, expiry and disabled-by-default ranking overlay. |
| [ ] P4 B6/B10/B11 | Analyst timeline, incident handoff, missing telemetry, audit export, benign replay and measured alert lag. |
| [ ] P4 B8–B9 | Customer firewall mapping, routing/zone validation, retention, cost and passive sensor benchmark. |
| [ ] P4 B7 | Non-production customer-approved containment, prerequisites, protected paths, durable expiry, reversal, drift and independent recovery verification. |
| [ ] P5 enterprise service | Customer-hosted signed release, federated identity, resource-scoped authorization, tenant isolation, transactional shared state, backups, restore, revocation, offboarding and operational support. |
| [ ] P5 performance, integration and security | Multi-account lab and live load results, cost, queue fairness, ticket/SIEM delivery, privacy retention/deletion, signed provenance, independently reviewed security assessment. |
| [ ] P6 pilot and expansion | Jointly agreed denominators and acceptance targets, owner-labelled blinded comparison, verified and unresolved examples, sponsor decision, support and offboarding. |
| [ ] Final product delivery | Update operator/API documentation and Word manual, rerun full system and clean-host install/upgrade/uninstall, complete release and owner-authorized delivery. |
