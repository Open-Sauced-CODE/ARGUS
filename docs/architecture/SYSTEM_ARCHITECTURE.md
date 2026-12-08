# System architecture

As built on `release/production-readiness`. Earlier design documents ([../ARCHITECTURE.md](../ARCHITECTURE.md),
[../ARGUS_v3_Tiered_Privacy_First_Remediation.md](../ARGUS_v3_Tiered_Privacy_First_Remediation.md)) describe the
research design; where they differ, this file and the code win.

![Architecture](../assets/architecture.png)

## 1. Components

| Component | Code | Responsibility |
|---|---|---|
| Desktop shell | `local_engine/desktop_main.py` | Tray app; starts the agent, opens the dashboard, `--smoke-test` |
| HTTP API | `backend/api_server.py` | `http.server`-based handler for both modes; access control; scan jobs; state manager (`STATE`) |
| Scanners | `local_engine/scanners/terraform_scanner.py`, `tfplan_scanner.py`, `aws_scanner.py`; `local_engine/repo_manager.py` | Turn sources into resource rows, findings and coverage |
| Coverage model | `local_engine/coverage.py` | `complete` / `partial` / `unreadable` / `out_of_scope` per account, region, collector and control |
| Pipeline | `local_engine/pipeline_orchestrator.py` | Graph → PageRank → MILP → airlock → T0–T3 → gate → trust decision |
| Risk | `risk/` | Attack-graph construction and Personalized PageRank |
| Planner | `prioritize/` | Budgeted interdiction MILP (HiGHS via SciPy/PuLP), baselines |
| Privacy | `privacy/airlock/`, `privacy/vault/`, `privacy/scrubbers/`, `privacy/iam_guard.py` | Projection, tokenisation, scrubbing, leak check, receipts; scan identity screening |
| Remediation | `remediate/patch_ir/`, `templates/`, `local_model/`, `remote_opt/`, `compiler/`, `pipeline/` | Patch-IR schema, drafting tiers, compilation to Terraform / boto3 with inverse |
| Verification | `verify/gate.py`, `policy/` | OPA/Rego, graph exposure, intent, principal checks |
| Trust (M2) | `ml/train_m2/`, trust engine in `local_engine` | Confidence and drift breaker; not certified, autonomy off |
| State | `local_engine/state_store.py` | SQLite: workspace snapshot, scan history and parameters, marks, approval queue, audit hash chain |
| Exports | `local_engine/hcl_writer.py`, `local_engine/remediation.py` | `.patch` files, pull requests, AWS CLI fixes, audit ZIP |
| Dashboard | `dashboard/` | React 18, TypeScript, Vite, Tailwind, Zustand; served by the agent |

## 2. Request flow (local agent)

```mermaid
sequenceDiagram
    participant B as Browser (dashboard)
    participant A as Agent API
    participant S as Scanner
    participant P as Pipeline
    participant D as SQLite
    B->>A: POST /api/scan/terraform {directory, async:true} + X-Argus-Token
    A->>A: token, Host and body-size checks
    A->>S: scan (job thread)
    S-->>A: resources, findings, coverage
    A->>P: graph, PageRank, MILP, airlock, T0-T3, gate
    P-->>A: findings with drafts, gate results, receipts
    A->>D: workspace snapshot, scan history, audit entry, queue rows
    B->>A: GET /api/scan/{id}/status (poll)
    B->>A: GET /api/overview, /api/findings, /api/compliance ...
```

## 3. Data model (SQLite, local agent)

| Table / record | Contents |
|---|---|
| Workspace snapshot | Latest findings, graph, compliance, receipts, tenant metadata, coverage (JSON) |
| Scan history | One row per scan: kind, target, counts, coverage summary, time |
| Scan parameters | The last scan's source, so **Re-scan** repeats exactly the same target |
| Node marks | User-set crown jewels and entry points |
| Approval queue | One row per finding needing review, with route and resolution |
| Audit log | `seq`, `at`, `kind`, `finding_id`, `actor`, `payload_json`, `prev_hash`, `hash` (SHA-256 chain from a genesis of 64 zeros) |
| Vault (separate DB) | Fernet-encrypted mapping from airlock tokens to real identifiers |

The hosted preview keeps the same structures in memory, seeded with the fictional sample.

## 4. Finding lifecycle

```mermaid
stateDiagram-v2
    [*] --> Open: scan reports it
    Open --> Approved: Approve fix
    Approved --> PatchExported: Export .patch
    Approved --> PROpened: Open PR (PR created)
    Approved --> BranchCreated: Open PR (branch only)
    PatchExported --> Verified: covered re-scan no longer reports it
    PROpened --> Verified: covered re-scan no longer reports it
    BranchCreated --> Verified: covered re-scan no longer reports it
    Approved --> Verified: covered re-scan no longer reports it
    Open --> Open: re-scan still reports it, or could not check it
    Verified --> [*]
```

`lifecycle.verification` records the three separate meanings of "verified": `gate` (the draft passed the
verification gate), `patch` (the patch was validated to apply) and `rescan` (a covered re-scan confirmed the fix).
Only the last one closes a finding.

## 5. Technology stack

| Layer | Technology |
|---|---|
| Agent and API | Python 3.13, standard-library `http.server` (`ThreadingHTTPServer`), SQLite |
| Analysis | NetworkX, NumPy, SciPy (HiGHS), PuLP, scikit-learn, pandas |
| Policy | Open Policy Agent v1.4.2 (Rego) |
| Infrastructure parsing | python-hcl2, Terraform plan JSON |
| AWS | boto3 / botocore (read-only calls) |
| Privacy | cryptography (Fernet), HMAC-SHA256, regex scrubbers, optional Microsoft Presidio |
| Models | Ollama (local, optional); any OpenAI-compatible endpoint for T2 (opt-in) |
| Dashboard | React 18, TypeScript, Vite, Tailwind CSS, Zustand, React Router |
| Packaging | PyInstaller (one-dir), Inno Setup 6 |
| CI | GitHub Actions; pytest; Playwright; cfn-lint; cfn-guard |

## 6. Frontend

- One API module (`dashboard/src/api/index.ts`) does every `fetch`. In local mode it reads the session token from
  `<meta name="argus-token">`, sends it as `X-Argus-Token`, and throws on failure; it never substitutes sample data.
- State lives in Zustand stores (`workspaceStore`, `findingsStore`). Pages render loading, empty ("No scan yet"),
  error and stale ("results from the scan taken …") states explicitly.
- The runtime target is `local` when the page was served by an agent (token meta present) and `cloud` for the
  hosted preview; the header shows which one is active.

## 7. Backend

- `ArgusAppHandler` routes by path; every POST body is size-capped before it is read.
- `_local_access_guard` enforces the token and `Host` rules; `_require_local` refuses local-only routes in the preview;
  sample-only routes refuse the agent.
- Scans run as background jobs (`SCAN_JOBS`) with stage progress; results are persisted through `StateManager`.
- `StateManager.recalculate` scores DPDP rules from what the latest scan reports; approvals do not change scores.

Route-level detail: [../api/API_REFERENCE.md](../api/API_REFERENCE.md); page-to-route mapping:
[../api/INTEGRATION_MATRIX.md](../api/INTEGRATION_MATRIX.md).
