# ARGUS Multi-Agent Remediation Workflow — Acceptance & Release Handoff

## 12 December 2026 · Hybrid workflow update

- `/workflows` selects Hybrid when the local engine reports a supported installed model and the operator has made no explicit choice. Rules-only remains selectable. `qwen3.5:4b` is the primary reasoner. Set `ARGUS_WORKFLOW_REASONER` to an installed `gemma4:e2b` or `llama3.2:3b` for an explicit alternative. `ARGUS_OLLAMA_ENABLED=0` disables model use. The existing `argus-m1-sft` and deterministic S3 Block Public Access paths retain their separate contract.
- The trace records real model calls, bounded inspections and outcomes. Ollama receives the applicable rule and only the projected evidence metadata for that task. It selects from typed repair operations. The renderer derives the exact Terraform diff from the pinned Git tree using owner-approved inputs and the existing patch tools. Invalid model replies get one correction within the step budget. Failed independent verification holds the candidate and shows the reasons.
- Hybrid supports narrow contracts for S3 encryption, versioning and logging, inline security-group ingress, literal full-admin IAM statement removal, and RDS source encryption. The owner supplies the private CIDR, exact unused-admin statement SID, protected logging destination or replacement-review acknowledgement where required. A fully checked source patch can enter human review. RDS replacement or migration and deployed application continuity remain separate obligations. [AWS RDS encryption guidance](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Overview.Encryption.html)
- The dedicated local demo fixture revision `7edc04c` adds a protected logging destination, an RDS encryption case and classification that triggers the versioning check. The staged Terraform passed format and validation checks. Live Qwen selected each of the six operations on the demo and the independent pinned pre/post OPA scans passed. An S3 encryption run went through live investigation, owner confirmation, exact-diff approval, local branch creation and a clean branch rescan. That run is source evidence. The earlier remote draft and merge results below describe a separate revision.

### Exercise the update locally

Start the local engine with the configured Ollama service and open `/workflows`. Scan the demo checkout or its staging directory and start from the analytics encryption finding. Observe the investigation and ownership handoff, then record the owner decision. Check the frozen diff and inspection results. Approve the exact candidate and use local branch mode for an offline rehearsal. Rescan that branch from the workflow. Use the acceptance manifest in the demo repo for the scenarios that require an explicit owner input.

The historical release record below retains the original evidence for the earlier workflow.

**Date:** 11 December 2026  
**Product Workspace:** `D:\ARGUS` (`main`, local commits ahead of `origin/main`; **not pushed upstream**)  
**Synthetic Client Demo Repository:** `https://github.com/Open-Sauced-CODE/Argus-Demo_Org` (`D:\Argus-Demo_Org`, `main` at `0bcfa3d`)  
**Dashboard Routes:** `/workflows` (integrated with `/approvals`, `/map`, `/inventory`, `/connections`)  
**Live Client PRs (Authorized Demo Repo):**  
- [Open-Sauced-CODE/Argus-Demo_Org#1](https://github.com/Open-Sauced-CODE/Argus-Demo_Org/pull/1) (`northstar-payroll-staging` — merged onto `main` at `70f9c20`)  
- [Open-Sauced-CODE/Argus-Demo_Org#2](https://github.com/Open-Sauced-CODE/Argus-Demo_Org/pull/2) (`northstar-public-portal-assets` — merged onto `main` at `9704d8c`)

---

## 1. Implementation & Delivery Summary

### 1.1 Product Commits (Local `D:\ARGUS` `main`)

`D:\ARGUS` `origin/main` remains at `1f4f899e64286918b03d37c7ca1a4418a8f5cfd0`. Nothing in `D:\ARGUS` has been pushed upstream pending explicit authorization.

| Order | Commit SHA | Summary |
|---|---|---|
| 1 | `6f44e6f1c2cf6ba2ed6448c8df7d9d77a0d405f9` | `feat(core): enterprise scanning, S3 contract, and Terraform edge resolution` |
| 2 | `96ef8949113cb8dc0745815a984bb96b6e529107` | `feat(workflow): durable multi-agent remediation workflow and draft PR dispatch` |
| 3 | `01ecb7fe9e052fbcfa97719123bc40d55d73606d` | `feat(dashboard): multi-agent workflow UI, diff review, and graph links` |
| 4 | `54784e3de27fcef18fbfb4c2b3a0e24990ad3407` | `fix(workflow): enforce workspace idempotency, expected_revision, protected-read matching, and non-blocking timeouts` |
| 5 | `3ad5c72e8fd45e3b52f15cff34dfc26c19dd7038` | `fix(contracts): move s3_contract outside frozen policy/ and restore projection.py` |
| 6 | `5a9adca58d72e45f1f2f2b4663ec676f2a259fc6` | `docs(release): add multi-agent workflow acceptance & handoff report` |
| 7 | `02584ea` | `docs(release): record full post-edit verification counts and actual tool versions` |
| 8 | *HEAD (UX, trace & merge closure)* | `feat(graph,workflow): layered attack map, live repo-agnostic agent trace, and PR merge finding closure` |

### 1.2 What Was Pushed and Where

| Repository | Remote URL | Pushed Refs / Commits | Status |
|---|---|---|---|
| **ARGUS product** (`D:\ARGUS`) | `https://github.com/Open-Sauced-CODE/ARGUS.git` | **None pushed** (`origin/main` stays at `1f4f899e64286918b03d37c7ca1a4418a8f5cfd0`; local `main` is ahead with commits above) | Awaiting explicit push authorization |
| **Synthetic Client Demo** (`D:\Argus-Demo_Org`) | `https://github.com/Open-Sauced-CODE/Argus-Demo_Org.git` | `refs/heads/main` -> `0bcfa3d` (includes merged PR `#1` `70f9c20`, merged PR `#2` `9704d8c`, and `envs/staging/network_and_analytics.tf` multi-category issues) | Pushed to authorized demo repo |

### 1.3 Baseline, Fixtures, and Pinned Versions

| Component | Identifier / Version / Digest |
|---|---|
| Demo baseline commit (`Argus-Demo_Org` `main`) | `0bcfa3d` (`Add multi-category staging network, IAM, and analytics fixtures` on top of merged `70f9c20` / `9704d8c`; original base `b7b6f1c`) |
| Demo acceptance manifest (`fixtures/acceptance_manifest.json`) | `manifest_version: "1.0"` (6 documented cases: `client-case-1-payroll-staging` [merged], `client-case-2-compliant-vault`, `client-case-3a-intended-public` [merged], `client-case-3b-external-dependency`, `client-case-4-sibling-separation`, `client-case-5-multi-category-staging` plus `northstar-invoices-staging` for live PAB Draft PR demos) |
| Product Terraform fixture | `testbeds/sample_dpdp_infra` |
| Workflow template | `s3-pab-remediation` version `1` (`local_engine/workflow_store.py`) |
| Pinned S3 policy contract | `s3-public-block/1` (`local_engine/s3_contract.py`), Rego `policy/generic/cis_s3_public_access_block.rego` SHA-256 `92eba66801e327a1dbadf5b7cadaa9c5c0d2c9ce1b887d6969379104d0f0caf9` |
| Frozen contract tag | `b5d4467` (verified via `tools/check_frozen.py`: 12/12 entries identical) |
| Scoped retrieval corpus | `argus-approved-corpus/1` (`local_engine/workflow_retrieval.py`) |
| Approved local Ollama model (optional) | `argus-m1-sft:latest`, digest `ded5fad28aadecc0b2bcdaac695ce47472f8808d1d2f1b6dc66ffe575405aed7` (2,783,458,426 bytes) |
| OPA binary | `D:\opa\opa.exe` (`Version: 1.21.1`, `Rego Version: v1`, Go `go1.27.1`; `.github/workflows/tests.yml` pins `v1.4.2` on Linux CI; `opa test policy/` `39/39` pass) |
| Dashboard route | `/workflows` (run list, drilldown, parallel workers, owner gate, diff review, Draft PR & verification receipts) |

### 1.4 Live Draft PR #1 Verification (`Open-Sauced-CODE/Argus-Demo_Org#1`)

Verified directly against GitHub REST API (`GET /repos/Open-Sauced-CODE/Argus-Demo_Org/pulls/1` and `/pulls/1/files`) and isolated git fetch:

- **PR URL:** `https://github.com/Open-Sauced-CODE/Argus-Demo_Org/pull/1`
- **State / Draft:** `state: "open"`, `draft: true`
- **Title:** `ARGUS: remediate cis.s3_public_access_block on northstar-payroll-staging`
- **Head:** `argus/wf-4f719e8d-a6c02496` at `416ab6625d798f86eec6e076122b71f1da7fe0c2`
- **Base:** `main` at `b7b6f1cdfebc7ff7ddcf9365bd9d38f3e6f284b9`
- **Changed files (`changed_files: 1`):** `envs/staging/payroll_storage.tf` only (4 insertions, 4 deletions setting `block_public_acls`, `block_public_policy`, `ignore_public_acls`, `restrict_public_buckets` to `true`)
- **Approved diff SHA-256:** `a6c0249662308a9f896fca3e8e39c997d9a0433c0249a34e7408c574302ddf01`

### 1.5 Graph Layout, Live Agent Trace, & Merge-to-Verified Closure

1. **Layered Attack Path Canvas (`dashboard/src/components/graph/AttackGraphCanvas.tsx`, `dashboard/src/pages/MapPage.tsx`, `dashboard/src/index.css`):**
   - Replaced clustered vertical stacking with a deterministic left-to-right topological DAG layout (`computeLayeredLayout` + barycenter crossing reduction, `colGap = 265`, `rowGap = 122`), auto-fit world transform, cubic Bezier S-curves, collision-avoided edge pills, interactive hover tooltips, zoom/pan, and a `Layers` group/expand toggle for unlinked crown-jewel buckets.
   - Updated **Shortest path** (`bfsShortestPathMany` in `MapPage.tsx`) to search across all modeled `isEntry` nodes (and attack-path sources) toward any crown jewel or selected target.
2. **Dynamic Repo-Agnostic Agent Thinking Trace (`local_engine/workflow_store.py`, `local_engine/workflow_engine.py`, `dashboard/src/pages/WorkflowsPage.tsx`):**
   - Added `record_trace_step` (`agent_trace` in SQLite `state_json`), `async_mode` step streaming, and the UI **Agent orchestration & thinking trace** timeline (`320ms` live polling while `queued` / `investigating` / `drafting`).
   - All agent thoughts/observations (`coord_scope`, `investigation`, `source_ownership`, `evidence_join`, `owner_decision`, `repair_draft`, `independent_verify`, `publish_pr`, `verify_source`, `sync_pr`, `verify_deployment`) are constructed strictly from the active repository's scan, graph edges, ownership records, and OPA verification (never exposing raw model `<think>` tokens). Removed hardcoded demo org/email literals from `local_engine/`, `backend/`, and `dashboard/src/`.
3. **PR Merge Sync & Fixed/Verified Finding State Transition (`local_engine/github_pr.py`, `backend/api_server.py`, `dashboard/src/pages/WorkflowsPage.tsx`, `dashboard/src/pages/ApprovalsPage.tsx`):**
   - Added `fetch_pr_status`, `WorkflowCoordinator.sync_pr_status`, `POST /api/workflows/runs/<id>/sync-pr`, and **Check PR Merge Status** in `/workflows`.
   - Review approval (`review-approve`) moves the finding out of **Pending Approval** (`APPROVED`); confirming a merged PR via clean base-branch rescan (or `verify-deployment`) removes the finding from Open Problems (`STATE.findings`) & Pending Approvals (`/api/approval-queue`) and records it under Fixed / Verified (`STATE.verified_findings`, `/approvals?tab=verified`).

---

## 2. Acceptance Matrix & Verification Results

### 2.1 Core Acceptance & Client Integration Cases

| Acceptance Case | Expected Result | Actual Result | How Checked | Sanitized Artifact / Output |
|---|---|---|---|---|
| **Frozen contracts (`tools/check_frozen.py`)** | All 12 frozen paths byte-identical to tag `b5d4467`; `s3_contract.check_policy` still enforced | **PASS** after moving `policy/s3_contract.py` -> `local_engine/s3_contract.py` and restoring `privacy/airlock/projection.py` to `b5d4467` | `.\.venv\Scripts\python.exe tools\check_frozen.py` and `test_s3_contract_check_policy_enforced` | `OK all 12 frozen path entries equal tag b5d4467`; tampered policy raises `ValueError("The S3 rule changed...")` |
| **Normal dashboard path** | Connect/scan -> graph/inventory -> finding -> `/workflows` -> parallel workers -> owner decision -> frozen diff -> branch/PR -> state survives reload | **PASS** | `tests/e2e/test_dashboard_e2e.py::test_multi_agent_workflow_browser_journey` (Edge) and `test_workflows_showcase_is_clearly_simulated` | `7 passed in 74.32s`; live `Agent orchestration & thinking trace`, `/map?pinned_rev=` banner preserved; `Workflow runs (1)` & `Diff SHA-256:` persisted across reload |
| **Same-workspace & cross-workspace isolation** | Other workspace cannot read runs, graph details, evidence links, or publish/export | **PASS** | `test_http_api_cross_workspace_isolation_and_post_cancel_effect` (`tests/test_workflow_orchestration.py`) | Cross-workspace GET/POST/evidence returns `403 WorkspaceAccessError`; wrong app role (`viewer`) blocked |
| **Owner gate & supported semantics** | Missing/contradictory authority pauses case; protected-read failure blocks PR; intended public & cross-account condition abstain | **PASS** | `test_end_to_end_org_cases_draft_pr_rescan_and_negative_cases` and `test_scope_stale_revocation_lease_and_post_cancel_guards` | `northstar-public-portal-assets` -> `escalated` (`intended_public`); `northstar-partner-settlement-staging` -> `escalated` (`unsupported_condition`); missing reader policy -> blocked |
| **Durability under retries & timeouts** | Duplicate start/approve/publish idempotent; stale `expected_revision` rejected (`409`); worker timeout non-blocking; branch+missing-PR reconciles without duplicate PR | **PASS** | `test_scope_stale_revocation_lease_and_post_cancel_guards`, `test_http_api_cross_workspace_isolation_and_post_cancel_effect`, `test_worker_timeout_nonblocking_and_local_branch_rescan_and_post_publish_lock` | Simulated branch-pushed + timeout reconciles to original Draft PR; post-cancel side effect recorded & surfaced |
| **Scope & stale approval** | Modified diff, base SHA change, repo mismatch, revoked reviewer, or changed owner intent invalidates approval; no unrelated files touched | **PASS** | `test_scope_stale_revocation_lease_and_post_cancel_guards`, `test_approval_digest_changes_with_target_patch_and_preconditions` | Stale approval rejected (`409`); only `envs/staging/payroll_storage.tf` modified |
| **Real client Draft PR (`Argus-Demo_Org#1`)** | `draft=true`, base `main` (`b7b6f1c`), head `argus/wf-4f719e8d-a6c02496` (`416ab662`), 1 changed file matching approved diff | **PASS** | Live GitHub API query + isolated git fetch & diff check (`b7b6f1c..416ab662`) | `https://github.com/Open-Sauced-CODE/Argus-Demo_Org/pull/1`; `draft: true`, `changed_files: 1` (`envs/staging/payroll_storage.tf`) |
| **Pre-fix vs PR branch verification** | Base (`b7b6f1c`) emits `cis.s3_public_access_block` & `dpdp.rule6_public_exposure` on `northstar-payroll-staging`; PR head (`416ab662`) removes targeted findings while leaving compliant siblings & companion cases intact; `source_verified` != `deployment_verified` | **PASS** | Isolated clean-clone scan of `D:\Argus-Demo_Org` (`b7b6f1c`) vs PR #1 head (`416ab662`) + `test_end_to_end_org_cases_draft_pr_rescan_and_negative_cases` | Base: `6` findings (`payroll-staging`, `public-portal`, `partner-settlement`); PR head: `4` findings (`payroll-staging` cleared; `payroll-prod` & `compliance-vault-prod` `0` findings; `CAN_ACCESS` modeled edges preserved) |
| **Rules-only vs `argus-m1-sft` Ollama operation** | Rules-only succeeds offline; `argus-m1-sft` succeeds when available; disabled/offline/malformed model falls back safely without bypassing verifier/gate | **PASS** | `test_retrieval_scope_withdrawal_and_ollama_fallback` and `test_real_ollama_argus_m1_sft_when_available` (`ARGUS_M1_SFT` live on local Ollama `0.40.21`) | Rules-only passes; live `argus-m1-sft` (`ded5fad28aad...`) passes `ready_for_review` + `eligible_for_pr=True`; malformed output rejected |
| **Independent variation generalization** | Varied folder structure, locals, and resource labels resolve and verify cleanly | **PASS** | `test_independent_variation_module_and_naming_generalizes` | `helvetia-ledger-exports-qa` (`infra/eu_ledger/storage.tf`) scanned, mapped, drafted, and verified |

### 2.2 Repository Test Suites & Build Results (after `3ad5c72` frozen-path fix and final test edits)

Note on pytest temp directory on Windows: this host's default Windows `%TEMP%` ACLs block default pytest temp creation, and running `tests/test_remediation.py` with `--basetemp` *inside* `D:\ARGUS` caused 4 expected failures because `find_git_root(tmp_path)` resolved the enclosing `D:\ARGUS\.git` instead of treating `tmp_path` as an external non-git folder. Running `pytest` with `--basetemp="$env:LOCALAPPDATA\Temp\argus_pytest_*"` (writable and outside the `D:\ARGUS` git tree) resolves both cleanly.

| Check / Suite | Command | Result |
|---|---|---|
| Frozen contracts | `.\.venv\Scripts\python.exe tools\check_frozen.py` | **PASS** (`OK all 12 frozen path entries equal tag b5d4467`) |
| OPA / Rego policy suite | `D:\opa\opa.exe test D:\ARGUS\policy\ -v` | **PASS** (`39/39`) |
| Workflow, repo-agnostic trace & PR merge closure | `ARGUS_REQUIRE_OPA=1 OPA_BIN=D:\opa\opa.exe .\.venv\Scripts\python.exe -m pytest --basetemp="$env:LOCALAPPDATA\Temp\argus_wf_all" tests/test_workflow_orchestration.py -rs -v` | **PASS** (`10 passed` in `164.52s`, including `test_no_hardcoded_demo_identifiers_in_product_code`, `test_async_agent_trace_and_pr_merge_resolves_finding_and_approval`, and live `test_real_ollama_argus_m1_sft_when_available`) |
| Backend API & Scan Jobs API | `ARGUS_REQUIRE_OPA=1 OPA_BIN=D:\opa\opa.exe .\.venv\Scripts\python.exe -m pytest --basetemp="$env:LOCALAPPDATA\Temp\argus_api_post" tests/test_backend_api.py tests/test_scan_jobs_api.py -rs -q` | **PASS** (`38 passed` in `56.09s`) |
| Dashboard TypeScript & Vite build | `cd dashboard; npm run typecheck; npm run build` | **PASS** (`tsc --noEmit`, `tsc && vite build` built `dist/` cleanly in `23.70s`; existing chunk >500 kB warning K-14) |
| Browser E2E suite (Microsoft Edge) | `ARGUS_E2E=1 ARGUS_E2E_CHANNEL=msedge OPA_BIN=D:\opa\opa.exe ARGUS_REQUIRE_OPA=1 .\.venv\Scripts\python.exe -m pytest --basetemp="$env:LOCALAPPDATA\Temp\argus_e2e_v2" tests/e2e/test_dashboard_e2e.py -rs -v` | **PASS** (`7 passed` in `74.32s`; includes live `Agent orchestration & thinking trace`, pinned `/map` banner, frozen diff approval, branch creation, and page reload persistence) |
| Argus-Demo_Org format, validate & scan | `terraform fmt -check -recursive`, `terraform init -backend=false && terraform validate` (staging), and `scan_terraform_directory` | **PASS** (`Success! The configuration is valid.`; `58` scanned resources, `11` findings across `cis.s3_public_access_block`, `dpdp.rule6_public_exposure`, `cis.sg_open_ingress`, `dpdp.rule6_sg_open_ingress`, `cis.iam_no_full_admin`, `cis.s3_default_encryption`, `dpdp.rule6a`, `dpdp.rule6_logging`; merged PR `#1` & `#2` buckets stay clear) |

---

## 3. Local Runbook: Starting ARGUS & Re-running Checks

### 3.1 Prerequisites

- Windows PowerShell (or POSIX shell), Python 3.12 (`3.12.8` at `D:\ARGUS\.venv`; CI targets Python 3.13 with `requirements-ci.txt` installed)
- Node.js 20+ (for building `dashboard/dist` if frontend files changed)
- OPA CLI at `D:\opa\opa.exe` (or on `PATH` / via `OPA_BIN`)
- Optional local model runtime: Ollama running at `127.0.0.1:11434` with `argus-m1-sft` pulled

### 3.2 Safe GitHub Credential Setup (No Secrets in Source, Logs, or Prompts)

ARGUS resolves a GitHub token only inside `local_engine/github_pr.py` (`resolve_github_token()`) and never persists tokens in SQLite, audit logs, browser state, or model inputs:

1. Create a **short-lived fine-grained Personal Access Token (PAT)** scoped **only** to the designated repository (`Open-Sauced-CODE/Argus-Demo_Org`) with minimum permissions:
   - **Contents:** Read and write
   - **Pull requests:** Read and write
2. Provide it in the shell session before launching ARGUS (or rely on Git Credential Manager if already authenticated for that repo):
   ```powershell
   $env:ARGUS_GITHUB_TOKEN = "<your-short-lived-scoped-pat>"   # or GITHUB_TOKEN
   ```
   *(In interactive PowerShell, you can prompt securely without echoing to command history using `Read-Host -AsSecureString` and converting in-memory, or sign in via `git credential-manager`.)*

### 3.3 Single Command Sequence (Normal Entry Point)

Build the dashboard once (if needed), pick an isolated `ARGUS_DATA_DIR`, and launch `deploy_dashboard.py --local` on a non-conflicting port (for example `8743`, leaving any installed desktop app on `8742` untouched):

**Rules-only profile (Ollama disabled by environment):**
```powershell
cd D:\ARGUS
cd dashboard; npm ci; npm run build; cd ..
$env:OPA_BIN = "D:\opa\opa.exe"
$env:ARGUS_DATA_DIR = "$PWD\.argus-local-demo"
$env:ARGUS_OLLAMA_ENABLED = "0"
.\.venv\Scripts\python.exe deploy_dashboard.py --local --port 8743
```

**Optional approved Ollama (`argus-m1-sft`) profile:**
```powershell
cd D:\ARGUS
$env:OPA_BIN = "D:\opa\opa.exe"
$env:ARGUS_DATA_DIR = "$PWD\.argus-local-demo"
$env:ARGUS_OLLAMA_ENABLED = "1"
# Ensure `ollama serve` is active and `ollama list` shows `argus-m1-sft:latest`
.\.venv\Scripts\python.exe deploy_dashboard.py --local --port 8743
```

Open `http://127.0.0.1:8743/` in the browser (the local server embeds the session token in the served HTML).

### 3.4 Re-running Verification Checks

```powershell
cd D:\ARGUS
$env:OPA_BIN = "D:\opa\opa.exe"
$env:ARGUS_REQUIRE_OPA = "1"
$tmp = "$env:LOCALAPPDATA\Temp\argus_verify"

.\.venv\Scripts\python.exe tools\check_frozen.py
& $env:OPA_BIN test policy\ -v
$p7 = Get-ChildItem tests\test_phase7_*.py | ForEach-Object { $_.FullName }
.\.venv\Scripts\python.exe -m pytest --basetemp="$tmp" tests\test_workflow_orchestration.py tests\test_enterprise_advisory.py privacy\tests\ ml\tests\ risk\tests\ prioritize\tests\ $p7 tests\test_backend_api.py tests\test_scan_jobs_api.py tests\test_remediation.py -q
cd dashboard; npm run typecheck; npm run build; cd ..
$env:ARGUS_E2E = "1"; $env:ARGUS_E2E_CHANNEL = "msedge"
.\.venv\Scripts\python.exe -m pytest --basetemp="$tmp\e2e" tests\e2e\test_dashboard_e2e.py -q
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $tmp
```

---

## 4. Five-Minute Demonstration Walkthrough

1. **Connect & Scan (`D:\Argus-Demo_Org` at `0bcfa3d`, or any customer Terraform repo)**
   - Open `http://127.0.0.1:8743/connections` (or **New scan -> GitHub / Local Terraform**).
   - Scan `D:\Argus-Demo_Org` (region `ap-south-1`). ARGUS confirms already-merged PR `#1` (`northstar-payroll-staging`) and PR `#2` (`northstar-public-portal-assets`) have `0` PAB findings, while detecting **11 findings across 58 resources** (`northstar-invoices-staging` S3 PAB + logging, `northstar-partner-settlement-staging` cross-account PAB, `northstar-analytics-events-staging` encryption/logging, `northstar-analytics-bastion-staging` open SSH/Postgres SG, and `analytics-batch-wildcard-policy` IAM `*/*` admin). Compliant `northstar-payroll-prod` and `northstar-compliance-vault-prod` show `0` findings.
2. **Inspect Layered Attack Map (`/map`)**
   - Open **Attack map** (`/map`) to see the non-overlapping left-to-right layered DAG layout with spaced nodes, smooth Bezier curves, clean role/status labels, and **Layers** group/expand toggle.
   - Click **Shortest path** to highlight active attack paths across modeled entry points and crown jewels without false warnings, or locate `arn:aws:s3:::northstar-invoices-staging` with its modeled `invoice-generator-worker` reader edge.
3. **Launch Workflow & Watch Live Agent Thinking Trace (`/workflows`)**
   - Open **Approvals** -> click **Run agent workflow** on `cis.s3_public_access_block` for `northstar-invoices-staging` (or start on any finding from any connected repository).
   - Choose `Rules-only (T0 deterministic template)` (or `Local Ollama (argus-m1-sft)`) and click **Run workflow**.
   - Watch **Agent orchestration & thinking trace** stream live (`in_progress` -> `completed`) as the **Coordinator**, **Investigation Worker**, and **Source & Ownership Worker** inspect the workspace dynamically, auto-populating accountable owner `priya.sharma@northstar-payroll.example` (`invoice-generator-worker`).
4. **Show Blocked / Abstained Companion Case**
   - Start a companion run on `northstar-partner-settlement-staging` (`unsupported_condition` cross-account policy `444455556666`). Confirm ARGUS transitions to **Escalated / Abstained** with **Open GitHub Draft PR** disabled.
5. **Owner Decision, Frozen Diff Review, & Draft PR**
   - Return to `northstar-invoices-staging`, confirm **Intended access = Private** with protected reader `invoice-generator-worker`, and click **Record owner decision**. Watch **Repair Drafter** and **Independent Verifier** trace through Patch-IR synthesis and OPA verification.
   - Inspect **3. Candidate repair, independent obligations & exact diff**, select role `security_reviewer`, approve the frozen diff (`review-approve` moves it out of Pending Approvals), and publish a Draft PR (or use **Create local branch** / **Export .patch** to demo safely without pushing another remote PR).
6. **Verify PR Branch, Sync Merge Status, & Move to Fixed**
   - Click **Verify PR branch (re-scan)** to confirm the PR commit clears the rule in an isolated clean clone (`Source verified`).
   - Once a PR is merged on GitHub, click **Check PR Merge Status** (`POST /api/workflows/runs/<id>/sync-pr`). ARGUS verifies the merged `main` branch cleanly, removes the resolved finding from Open Problems (`/` & `/compliance`) and Pending Approvals (`/approvals`), and records it under **Fixed** (`/approvals?tab=verified`).

---

## 5. Pending Release Limits

1. **Product upstream push withheld:** Commits `6f44e6f`, `96ef894`, `01ecb7f`, `54784e3`, `3ad5c72`, `5a9adca`, `02584ea`, and the latest graph/trace/merge-closure commit remain local on `D:\ARGUS` `main`; pushing to `Open-Sauced-CODE/ARGUS` requires explicit authorization.
2. **Source verification vs live cloud closure:** `source_verified` proves only that the PR commit clears the Rego rule in Terraform source. Live cloud closure (`deployment_verified`) requires an authorized merge, real infrastructure deployment, and a fresh AWS `GetPublicAccessBlock` provider read (`local_engine/s3_contract.py` + `local_engine/coverage.py`); simulated deployment replay is clearly labeled `SIMULATED REPLAY`.
3. **Narrow first-release repair scope:** Automated workflow drafting supports `cis.s3_public_access_block` / `dpdp.rule6_public_exposure` single-bucket Public Access Block fixes on Terraform repositories. Cross-account policies, intentionally public buckets, RDS, IAM, and SG changes abstain or escalate to human review.
4. **M2 uncertified / no autonomy:** M2 confidence scoring remains uncertified (`docs/PHASE6_RESULTS.md`); automatic application is disabled (`K-10`), and every PR or patch export requires human review.
5. **Model management & trust limits:** `argus-m1-sft` is optional and disabled in hosted showcase mode; runtime model selection remains name-based (`K-22`, pending Stage 2 approval in `docs/ai/MODEL_MANAGEMENT_PROPOSAL.md`), though every model draft still passes the deterministic verifier and OPA gate.
6. **CI & commercial launch blockers:** GitHub Actions Linux CI (`.github/workflows/tests.yml`), `cfn-lint`/`cfn-guard`, and `tools/docs/build_product_docx.py` (`matplotlib` / `tools/docs/requirements.txt` not installed in local `.venv`) were not run locally (`K-11`); commercial launch blockers `K-01`..`K-05` (license, model license review, code signing, legal pages/TLS) remain unchanged as documented in `docs/release/PRODUCTION_READINESS_REPORT.md`.
