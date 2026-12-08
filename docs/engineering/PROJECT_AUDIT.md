# Project audit

Audit of the repository at `3c2465a` (December 2026), done from the source code rather than the README.
It records what the product actually does, where it falls short, and what changed in response.
The feature-level status table lives in [FEATURE_MATRIX.md](FEATURE_MATRIX.md); open problems live in [KNOWN_ISSUES.md](KNOWN_ISSUES.md).

## 1. What ARGUS is

ARGUS is a cloud-security remediation workbench for small teams that run AWS and Terraform. It:

1. reads Terraform (folder, Git repository or `terraform show -json` plan) or live AWS control-plane metadata with a read-only identity;
2. evaluates DPDP- and CIS-mapped Rego policies with Open Policy Agent;
3. builds an attack graph and picks a budget-limited set of fixes with a MILP interdiction model;
4. drafts fixes (deterministic templates first, an optional local model second), checks every draft with a four-part verification gate, and queues it for human review;
5. exports reviewed fixes as Terraform patches, pull requests or AWS CLI commands, and confirms them with a re-scan.

Analysis runs on the customer's machine (the "local agent"). A hosted preview runs the same dashboard against fictional sample data.

## 2. Architecture as built

| Layer | Code | Notes |
|---|---|---|
| Desktop agent | `local_engine/desktop_main.py` | Tray app; serves the API and the built dashboard on `127.0.0.1:8742` (falls back to a free port). Per-launch session token. |
| HTTP API | `backend/api_server.py` | Single `http.server` handler, two modes: `local_agent` (real scans, SQLite state) and `cloud_showcase` (sample data, no scanning). |
| Scanners | `local_engine/scanners/{terraform,tfplan,aws}_scanner.py` | AWS scanner runs `privacy/iam_guard` before any resource read. |
| Pipeline | `local_engine/pipeline_orchestrator.py` | Graph → PPR → MILP → Airlock → T0/T1/T2/T3 → gate → trust decision. |
| Remediation | `remediate/` | Patch-IR schema, templates (T0), local model client (T1), compiler with inverse patch, pipeline. |
| Verification gate | `verify/gate.py` + `policy/` | OPA policy check, modeled graph exposure, intent check, no-new-principal check. |
| Privacy | `privacy/` | Airlock (projection, tokenisation, scrubbing, leak check, receipts), vault, IAM guard. |
| Prioritisation | `prioritize/` | Interdiction MILP (HiGHS via SciPy), evaluation helpers, naive baselines. |
| Trust (M2) | `ml/train_m2/`, `local_engine` trust engine | Not certified (Phase 6 Path B). Autonomy is off; every candidate goes to human review. |
| State | `local_engine/state_store.py` | SQLite (`%LOCALAPPDATA%\ARGUS\argus_state.db`): workspace snapshot, scan history, marks, audit hash chain, approval queue. |
| Dashboard | `dashboard/` | React 18 + TypeScript + Vite + Tailwind + Zustand. |
| Packaging | `packaging/` | PyInstaller spec, Inno Setup installer, Windows build script. |

## 3. Baseline test results (before changes)

| Suite | Result |
|---|---|
| `tests/` (API, scanners, Phase 7 compiler / gate / pipeline / trust, scan jobs) | 185 passed |
| `risk/tests` | 52 passed |
| `privacy/tests` | 98 passed, 7 skipped |
| `prioritize/tests` | 110 passed, 1 failed (`test_allowed_paths_only_changed`, a Phase 3 branch-scope guard that fails on any other branch; now skipped off `phase3/*`) |
| `ml/tests` | 126 passed |
| CI (`.github/workflows/tests.yml`) | Runs only `risk/tests privacy/tests ml/tests/test_contracts_doc.py`: the scanners, gate, pipeline, API and dashboard are untested in CI |

## 4. Verified defects (from code reading, confirmed by tests where noted)

| # | Defect | Where | Severity |
|---|---|---|---|
| 1 | Approving a finding returns "approved & applied" and the finding stops counting against compliance, although nothing was deployed | `backend/api_server.py` `recalculate`, approve route; `pipeline_orchestrator._build_compliance_summary`; `dashboard/src/api/index.ts` `isFindingResolved` | P0 |
| 2 | A re-scan marks a previously acted-on finding VERIFIED whenever it is missing, even if the scanner could not read the resource (AWS read errors are free-text warnings) | `carry_over_findings`, `aws_scanner.scan_aws_account` | P0 |
| 3 | A request flagged `rescan` carries decisions (and verifications) across to a different target | `_execute_scan`: `carry = rescan or (...)` | P0 |
| 4 | Unreadable S3 settings default to failing values (false findings) | `aws_scanner._scan_s3` | P1 |
| 5 | When the agent serves the dashboard itself (API base `''`), failed requests silently fall back to bundled sample data | `dashboard/src/api/index.ts` `safeFetch` | P0 |
| 6 | Local mode starts from the fictional sample workspace, so local pages show sample findings before the first scan | `StateManager.reset`, page initial state, `findingsStore` | P0 |
| 7 | Scanner-role CloudFormation templates exist locally but were never committed (`.gitignore` rule `aws/` matches `deploy/aws/`) | `.gitignore:39` | P0 |
| 8 | Planner shows each selected fix's impact as an equal share of the joint reduction | `pipeline_orchestrator._compute_graph_and_interdiction` | P1 |
| 9 | Lambda `AuthType=NONE` is treated as internet exposure without resource-policy evidence | `aws_scanner._scan_lambda` | P1 |
| 10 | `docker-compose.yml` publishes Neo4j with a fallback password; `deploy_ec2.ps1` disables SSH host-key checking | root | P1 |
| 11 | User-facing hackathon, judge and certification wording; wrong sample metrics (see §5) | dashboard, README, API | P1 |
| 12 | `POST /api/pipeline/run` has no mode check: in local mode it saves fictional `F-LIVE-*` findings into the real workspace (they reach the approval queue) | `api_server.py` pipeline/run route | P0 |
| 13 | `POST /api/pipeline/reset` has no mode check or confirmation: in local mode it replaces the saved scan with the demo seed | `api_server.py` pipeline/reset route, `ArchitecturePage.tsx` | P0 |
| 14 | After an agent restart the session token changes; an open tab gets 401 on every data route while `/api/health` still succeeds, and the pages fall back to sample data unlabelled | `api/index.ts` `safeFetch`, `DataSourcePill.tsx` | P0 |
| 15 | `/api/health` reports both ARGUS models as active whatever Ollama has; the approval path invents a privacy receipt ("verified by OPA Rego gate", zero scrubber hits) without running the Airlock | `api_server.py` health route, `approve_finding` | P1 |
| 16 | `connect_tenant` returns fixed counts (48 nodes / 112 edges / score 54) and a fixed default account id; a real scan leaves the demo `dpdp_score` and `tenant_id` in place | `api_server.py` | P1 |
| 17 | Phase 7 endpoints `/api/approval-queue`, `/api/audit-log`, `/api/trust/status`, `/api/findings/{id}/remediate`, `/api/trust/breaker/*` have no dashboard caller | dashboard | P2 |

## 5. User-facing copy audit

Categories: **HF** hackathon framing, **UC** unverifiable claim, **SM** stale or wrong metric, **DO** demo-only content.

| Location | Problem | Cat |
|---|---|---|
| `/api/health` (`api_server.py`) | Returns a `hackathon` field | HF |
| `workspaceStore.ts`, `HeaderBar.tsx` | Default sandbox persona is "Hackathon Judge / Evaluator", "Evaluation Jury", "Select Evaluation Persona" | HF |
| `OverviewPage.tsx` | "Campus to Cloud Hackathon • Pre-Seeded Evaluation Sandbox", "Judge Demo Mode", "14 findings" (sample has 12), "95.21% OOF" | HF / SM |
| `NavRail.tsx` | Hardcoded `95.2%` and `v2.0` badges; "Demo" badge on the tour | SM |
| `OnboardingTutorial.tsx` | "₹250 Crores" penalty claim, "exact mathematical probability", "K=3 cuts 90.6% → 31.0%" (sample gives 58.6% at K=3), "cryptographically signed… irrefutable evidence" | UC / SM |
| `ArchitecturePage.tsx`, `api/index.ts` fallback, `api_server.py` `/api/architecture` | Fictional "SwasthyaPay" case study shown as real with "98% (Certified)", "100% compliant", "<2.5 s", "4.2M records"; "Judge Sandbox"; a CI GitHub Action that does not exist | UC / HF |
| `PipelinePage.tsx` | "Zero-Egress Certified", fake HMAC shown as a receipt, "Certified Tier 1 fix: pre-approved for auto-commit" (contradicts uncertified M2), "31.0%", "~84ms" | UC / SM |
| `ResultsPage.tsx` | "Audited", "Statistical Safety Proof", hardcoded 189/189, Pass@8 and "0.00% unsafe" figures not in `/api/benchmarks` | UC / SM |
| `DownloadsPage.tsx`, `DocsPage.tsx`, `ProofPage.tsx` | "open-source hackathon/research build", "guarantees", "certified" receipts, hardcoded `v2.0` | HF / UC |
| `StartupConnectModal.tsx` | Default org "SwasthyaPay…", "48 Nodes, 112 Edges" (sample graph is 8/9), DPDP "Section 15" miscitation | DO / SM / UC |
| `README.md` | Hackathon / capstone framing, TODOs for Demo Day, links to `docs/hackathon/` | HF |
| `LICENSE`, `SECURITY.md` | "for hackathon or academic evaluation"; SECURITY.md calls the product open source although the licence is proprietary; personal email addresses | HF / UC |
| `mockBenchmarks.json`, `releases/benchmarks.json` | Person names and internal phase labels shown on `/results` | HF |

Kept as historical record (not user-facing product copy): `docs/hackathon/**`, `docs/paper/**`, `docs/poster/**`, `docs/EL_Report/**`, `docs/PHASE*_*.md`, `docs/phase*/`, `ml/**` reports, git history.
