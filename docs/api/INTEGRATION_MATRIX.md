# Frontend ↔ backend integration matrix

How each dashboard action reaches the API, which handler serves it, and what it writes.
Source of truth: `dashboard/src/api/index.ts` (the only module that calls `fetch`) and the route table in `backend/api_server.py`.
Full request and response shapes are in [API_REFERENCE.md](API_REFERENCE.md).

## Access rules

| Rule | Behaviour |
|---|---|
| Runtime mode | `ARGUS_RUNTIME_MODE` = `local_agent` (desktop agent) or `cloud_showcase` (hosted preview, default). Routes marked *local* return `403 LOCAL_ENGINE_REQUIRED` in the preview. |
| Session token | Local agent only. Required on every `/api/*` route except `/api/health` and `/api/local/status` (which returns a trimmed payload without the token). Sent as `X-Argus-Token`; the agent injects it into the `index.html` it serves. |
| Host check | Local agent only. Requests whose `Host` is not loopback are rejected (DNS-rebinding defence). |
| Persistence | Local agent: SQLite under `%LOCALAPPDATA%\ARGUS` (`ARGUS_DATA_DIR` overrides). Preview: in memory, shared by all visitors, reset on restart. |
| Sample data | Only the hosted preview serves the fictional sample workspace. In local mode the client never substitutes sample data for a failed request. |

## Matrix

| Page | User action | Endpoint | Handler | State written | Verification |
|---|---|---|---|---|---|
| All pages | Boot, then poll every 20 s | `GET /api/health`, `GET /api/findings`, `GET /api/local/status` | inline, `findings_snapshot`, `get_local_status_payload` | — | E2E |
| Overview | Load, change budget | `GET /api/overview?budget=K`, `GET /api/graph` | `StateManager.get_overview`, `STATE.graph` | — | E2E |
| Attack Map | Load | `GET /api/graph`, `GET /api/interdiction?budget=K` | `_slice_interdiction_for_budget` | — | E2E |
| Attack Map | Mark crown jewel / entry point | `POST /api/graph/nodes/{id}/marks` (*local*), then poll `GET /api/scan/{id}/status` | `STATE.set_mark` + re-scan job | SQLite `node_marks`, workspace | API test |
| Inventory | Load | `GET /api/inventory` (*local*) | `get_inventory_payload` | — | E2E |
| Plan | Load, change budget | `GET /api/interdiction?budget=K` | as above | — | E2E |
| Compliance | Load | `GET /api/compliance` | `STATE.recalculate` | — | E2E + unit |
| Approvals | Load | `GET /api/findings?include_verified=1` | `findings_snapshot`, `verified_snapshot` | — | E2E |
| Approvals | Approve | `POST /api/approvals/{id}/approve` | `STATE.approve_finding` | finding `APPROVED` (still open), audit entry, queue row | API + E2E |
| Approvals | Export patch | `POST /api/approvals/{id}/export-patch` (*local*) | `export_patch_file` | `.patch` under the data dir; `remediation_status=PATCH_EXPORTED` (still open) | API + E2E |
| Approvals | Open pull request | `POST /api/approvals/{id}/open-pr` (*local*) | `open_pull_request` | git branch / commit / push; `remediation_status=PR_OPENED` (still open) | API test |
| Approvals | Copy AWS CLI fix | `GET /api/approvals/{id}/cli-fix` (*local*) | `aws_cli_fix` | — | API test |
| Approvals | Re-scan | `POST /api/scan/rescan` (*local*) | `start_scan_job` with the saved source | new scan; fixes confirmed only where coverage allows | API + E2E |
| Approvals | Download audit ZIP | `GET /api/audit/export` (*local*) | `build_audit_bundle_zip` | — | API test |
| Privacy Proof | Load | `GET /api/receipts` | `STATE.receipts` | — | E2E |
| Setup & Health | Load, re-check | `GET /api/local/doctor`, `GET /api/local/scanner-role`, `GET /api/scans` (*local*) | `get_doctor_payload`, `get_scanner_role_payload`, `get_scans_payload` | scanner-role template copied to the data dir | API + E2E |
| Setup & Health | Start Ollama | `POST /api/local/ollama/start` (*local*) | `ensure_ollama_running` | starts a process | manual |
| New scan (modal) | Pick folder / file | `POST /api/local/dialog/folder`, `/file` (*local*) | `pick_local_path` | — | manual |
| New scan (modal) | Start scan | `POST /api/scan/{terraform,tfplan,github,aws}` with `async: true` (*local*), poll `GET /api/scan/{id}/status` | `_handle_scan_request` → `_run_scan_job` | SQLite workspace, scan history, scan params, audit, queue | API + E2E |
| New scan (modal) | List AWS profiles | `GET /api/local/aws-profiles` (*local*) | `list_aws_cli_profiles` | — | API test |
| Results | Load | `GET /api/benchmarks` | static `releases/benchmarks.json` | — | E2E |
| Downloads | Load, probe agent, model import / pull | `GET /api/releases`, `GET {agent}/api/local/status`, `/api/local/models/*` | releases manifest, `ollama_manager` | Ollama models (user-initiated) | manual |
| Docs | Load | `GET /api/docs` | static | — | E2E |
| Live Pipeline | Run sample scenario | `POST /api/pipeline/run` (preview only) | `execute_pipeline_scenario` | sample finding (preview memory) | API test |
| Architecture | Reset sample workspace | `POST /api/pipeline/reset` (preview only) | `STATE.reset` | preview memory | API test |

## Endpoints without a dashboard caller

`GET /api/approval-queue`, `GET /api/audit-log`, `GET /api/trust/status`, `GET /api/trust-records/{id}`, `POST /api/findings/{id}/remediate`, `POST /api/trust/breaker/{outcome,reset}`, `GET /api/tenant/status`. They are covered by API tests and documented in the API reference; see [KNOWN_ISSUES.md](../engineering/KNOWN_ISSUES.md) for the plan to surface them.
