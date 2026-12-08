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
| C-01 | CI runs the real workflow | P0 | E-04, D-02 | Job with pinned OPA (fails if missing); verifier, pipeline, API and re-scan tests; dashboard typecheck + build; no AWS, Ollama or GPU | VERIFIED | `.github/workflows/tests.yml` (python, opa, cfn, dashboard, e2e jobs); all four jobs pass on GitHub's Linux runners (run 48093226031, commit `a49220b`) after fixes for a missing dashboard build, OPA in the e2e job and CRLF-only test assumptions; failing tests are annotated on the run |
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
