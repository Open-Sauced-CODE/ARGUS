# ARGUS HTTP API reference

This reference is derived from `backend/api_server.py` (`ArgusAppHandler`) and the helpers it calls, and was
checked against `tests/test_backend_api.py`, `tests/test_scan_jobs_api.py`, `tests/test_audit_chain.py`,
`tests/test_hybrid_engine.py` and `tests/test_phase7_api.py`. Where this document and the code disagree, the code
is correct. See also [INTEGRATION_MATRIX.md](INTEGRATION_MATRIX.md).

## 1. Overview

### 1.1 Runtime modes

The mode is read from `ARGUS_RUNTIME_MODE` on every request. Any value other than `local_agent` (including unset)
means `cloud_showcase`.

| Mode | Purpose | Data | Access control |
|---|---|---|---|
| `local_agent` | Desktop agent: real scans, patch export, pull requests | SQLite store in the data directory; empty workspace until the first scan | Loopback `Host` check and session token on `/api/*` (section 2) |
| `cloud_showcase` | Hosted preview | Fictional sample workspace (SwasthyaPay) held in process memory | None |

In `cloud_showcase` there is no SQLite store. The workspace, audit log and approval queue live in one process-wide
object, so every client of that process sees (and can change) the same state, and it is lost on restart.

### 1.2 Base URL and startup

| How it is started | Bind address |
|---|---|
| Desktop agent, `local_engine/desktop_main.py` | `http://127.0.0.1:8742` (`--port`). If the port is taken it binds a random free loopback port instead. |
| `python deploy_dashboard.py --local` | `http://127.0.0.1:8742` |
| `python deploy_dashboard.py [port]` (showcase) | `0.0.0.0:8000` by default |
| `python backend/api_server.py [port]` | port 8000 by default; `127.0.0.1` in `local_agent`, `0.0.0.0` otherwise |

The same server also serves the dashboard SPA from `dashboard/dist` (section 3.11).

### 1.3 Data directory (`local_agent`)

`ARGUS_DATA_DIR` if set, else `%LOCALAPPDATA%\ARGUS` on Windows, else `~/.argus`.

| Path | Written by |
|---|---|
| `argus_state.db` | SQLite tables `workspace_state` (current workspace), `scan_history`, `scan_params` (last scan request), `audit_log`, `approval_queue`, `node_marks` |
| `exports/` | `.patch` files (export-patch), copies of the scanner-role templates |
| `repos/` | Shallow clones made by GitHub scans (kept after a successful scan) |
| `modelfiles/` | Modelfiles written by model import |
| `external_id` | Per-install `sts:ExternalId` (scanner-role helper) |
| `trust/drift_breaker.json` | Drift breaker state |
| `logs/` | Desktop agent log |

If the SQLite store cannot be opened, the server keeps state in memory instead.

### 1.4 Request and response conventions

- Request bodies are JSON objects. A body that is not valid JSON, or is not an object, is treated as `{}` (no 400
  for malformed JSON; required-field checks then fail instead).
- Many body fields accept both camelCase and snake_case (`orgName`/`org_name`, `planPath`/`plan_path`, ...).
- Boolean flags `async`, `push` and the query flag `include_verified` are parsed leniently: strings `1`, `true`,
  `yes`, `on` (any case) are true, other strings are false, non-strings use truthiness. The drift-breaker fields
  `ok` and `severe` use plain truthiness (section 5).
- Responses are indented JSON with `Content-Type: application/json; charset=utf-8` and `Vary: Origin`.
- Timestamps are UTC ISO-8601 strings, mostly `YYYY-MM-DDTHH:MM:SSZ`.
- Trailing slashes are ignored. Path parameters are URL-decoded except on three routes (section 5).

### 1.5 Errors and status codes

Every JSON error has `error` (a human-readable string). Some add `code` and context fields such as `message`,
`finding_id`, `scan_id`, `active_scan_id`, `forbidden_permissions`, `branch`, `ollama`, `runtime_mode`,
`downloads_path`.

| `code` | Status | Meaning |
|---|---|---|
| `TOKEN_REQUIRED` | 401 | Missing or wrong session token (`local_agent`) |
| `HOST_NOT_ALLOWED` | 403 | `Host` header is not a loopback name or an allowed host (`local_agent`) |
| `LOCAL_ENGINE_REQUIRED` | 403 | Local-only route called in `cloud_showcase` |
| `SAMPLE_ONLY` | 403 | Showcase-only route called in `local_agent` |
| `IAM_GUARD_BLOCKED` | 403 | Synchronous AWS scan refused because the identity can read data |
| `NO_PREVIOUS_SCAN` | 400 | Re-scan requested with no saved scan |
| `SCAN_NOT_FOUND` | 404 | Unknown scan id |
| `SCAN_IN_PROGRESS` | 409 | Another scan is running |
| `NOT_FOUND` | 404 | Unknown `/api/...` path (GET) |
| `BODY_TOO_LARGE` | 413 | POST body over 64 KiB (`cloud_showcase`) or 64 MiB (`local_agent`); refused unread |
| `INTERNAL_ERROR` | 500 | Unexpected exception in a handler (`detail` included in `local_agent` only) |

Status codes the handler sends: 200, 202 (scan or model pull started), 204 (OPTIONS), 400, 401, 403, 404,
409, 413, 500, 503. The base `http.server` adds 501 for unsupported methods (PUT, DELETE, ...). Unknown
`GET /api/...` paths return a JSON 404; other unknown GET paths fall through to the dashboard page (client-side
routing). An unknown `POST` returns 404 `{"error": "Not Found"}`.

## 2. Access control

`cloud_showcase` applies no access control. In `local_agent` each request goes through these checks:

1. **Host header** (`_host_allowed`). The hostname in `Host` must be `127.0.0.1`, `localhost`, `::1` or a name
   listed in `ARGUS_ALLOWED_HOSTS` (comma-separated). Otherwise 403 `HOST_NOT_ALLOWED`. This applies to every
   method and path, including static files and OPTIONS, and blocks DNS rebinding.
2. **Session token** (`_token_ok`). Every `/api/*` path except `TOKEN_EXEMPT_API_PATHS` (`/api/health`,
   `/api/local/status`) needs the token, sent as the `X-Argus-Token` header or, when that header is absent or
   empty, as the `argus_token` query parameter (used for the audit-export download link). Comparison is
   constant-time. Failure: 401 `TOKEN_REQUIRED` with a `message`.
   - The token is `ARGUS_SESSION_TOKEN` if set, otherwise a random value generated per process.
   - The server injects it into `index.html` as `<meta name="argus-token" content="...">`. That page is served
     with `Cache-Control: no-store`, `X-Frame-Options: DENY`, `Content-Security-Policy: frame-ancestors 'none'`
     and `Referrer-Policy: no-referrer`.
   - Paths outside `/api/` (static files, `/downloads/files/`, `/previews/`) need no token.
3. **Body size.** A POST with `Content-Length` over 1 MiB and no valid token is not read; the connection is
   closed after the reply (401 for non-exempt paths). Authenticated requests and `cloud_showcase` have no limit.
4. **Mode checks.** Local-only routes answer 403 `LOCAL_ENGINE_REQUIRED` in `cloud_showcase` (with
   `runtime_mode`, `message` and `downloads_path: "/downloads"`). Showcase-only routes answer 403 `SAMPLE_ONLY`
   in `local_agent`. The token check runs first, so an unauthenticated call gets 401 before either.

**CORS** (`_cors_origin`):

| Mode | `Origin` | `Access-Control-Allow-Origin` |
|---|---|---|
| `local_agent` | none | not sent (same-origin dashboard) |
| `local_agent` | loopback (`http`/`https`, host `127.0.0.1`/`localhost`/`::1`, any port) | the origin, on any route (token still required) |
| `local_agent` | a portal origin | the origin, only on `/api/health` and `/api/local/status` |
| `local_agent` | anything else | not sent |
| `cloud_showcase` | a portal or loopback origin | the origin |
| `cloud_showcase` | anything else, or none | `*` |

Portal origins are the comma-separated `ARGUS_PORTAL_ORIGINS` plus `http://13.201.224.53` and
`http://ec2-13-201-224-53.ap-south-1.compute.amazonaws.com` (exact match after removing a trailing `/`). When an
origin is granted the server also sends `Access-Control-Allow-Methods: GET, POST, OPTIONS` and
`Access-Control-Allow-Headers: Content-Type, Accept, X-Argus-Token`; in `local_agent` with a specific origin it
adds `Access-Control-Allow-Private-Network: true`. No `Allow-Credentials` header is sent.

**OPTIONS** on any path returns 204 with those headers. Preflights carry no token, so in `local_agent` only the
Host check applies.

## 3. Routes

Legend. **Modes**: `both`; `local` (403 `LOCAL_ENGINE_REQUIRED` in the showcase); `showcase` (403 `SAMPLE_ONLY`
in the local agent). **Token**: whether `local_agent` requires the session token (the showcase never does).

### 3.1 Health and meta

| Method | Path | Modes | Token |
|---|---|---|---|
| GET | `/api/health` | both | no |
| GET | `/api/releases` | both | yes |
| GET | `/api/benchmarks` | both | yes |
| GET | `/api/docs` | both | yes |
| GET | `/api/architecture` | both | yes |

- **`GET /api/health`**: `status` (`"healthy"`), `platform`, `version` (`latest_version` from
  `releases/manifest.json`, or `"dev"`), `runtime_mode`, `can_scan_local`, `can_run_local_llm`,
  `compliance_engines[]`, `remote_model_tier_enabled` (`ARGUS_T2_ENABLED` opt-in), `data_handling` (text),
  `m1_primary_model`, `m2_certified`, `autonomy_status` (`CERTIFIED_AUTO_APPLY` | `HUMAN_REVIEW_ONLY`),
  `verification_gate`, `ollama_available`, `airlock_available`, `gate_available`, `local_engine_available`.
  The four `*_available` booleans say whether the Python modules imported; `ollama_available` does not mean
  Ollama is running.
- **`GET /api/releases`**: the contents of `releases/manifest.json` plus `runtime_mode`. An artifact whose
  `download_url` points at `/downloads/files/<name>` is rewritten to its `portal_download_url` when the file is
  not present locally. Without a readable manifest: a fallback object (`product`, `latest_version: "v2.0.0"`,
  `repo_url`, `live_portal_url`, `desktop_build_status: "PLACEHOLDER_PENDING_BUILD"`, `current_release`,
  `versions`).
- **`GET /api/benchmarks`**: `releases/benchmarks.json` as stored, plus `runtime_mode`. When the local engine
  imports, `m2_ltt_governance.{certified, tau_star, status, message}` is overwritten from the live M2 status.
- **`GET /api/docs`**: fixed content: `title`, `runtime_mode`, `hybrid_layers[]`, `dpdp_rule_matrix[]`,
  `iam_guard_forbidden_sample[]`, `patch_ir_schema` (from `remediate/patch_ir/schema.json`, or a built-in
  `{required, ops_enum}`).
- **`GET /api/architecture`**: fixed content: `title`, `runtime_mode`, `case_study`, `hybrid_topology`,
  `pipeline_layers[]`, `deployment_options[]`.

### 3.2 Workspace reads

| Method | Path | Modes | Token |
|---|---|---|---|
| GET | `/api/overview?budget=<int>` | both | yes |
| GET | `/api/graph` | both | yes |
| GET | `/api/findings[?include_verified=1]` | both | yes |
| GET | `/api/findings/{finding_id}` | both | yes |
| GET | `/api/compliance` | both | yes |
| GET | `/api/interdiction?budget=<int>` | both | yes |
| GET | `/api/approvals` | both | yes |
| GET | `/api/tenant/status` | both | yes |
| GET | `/api/inventory` | local | yes |

- **`GET /api/overview`**. `budget` defaults to 3 (non-integers become 3); the interdiction slice clamps it to
  0..10. Fields: `scan_id`, `region`, `scanned_time`, `is_on_device`, `runtime_mode`, `source_mode`,
  `user_name`, `certified`, `headline`, `subline`, `action_button_label`, `auto_apply_threshold_pct`,
  `waiting_findings[]` (first 4 findings needing approval; these objects have no `lifecycle`), `compliance[]`,
  `interdiction`, `pending_approvals_count`, `graph_summary {total_nodes, total_edges}`, `data_source`
  (`showcase` | `live_scan` | `none`), `last_scan` (`{scan_id, scanned_at, source_type, target, account_ids,
  regions}` or null), `verified_count`, `warnings[]`, `coverage_summary`. In `local_agent` before the first scan
  the headline is `"No scan yet."` and `data_source` is `none`.
- **`GET /api/graph`**: the workspace graph `{nodes[], edges[]}`. Node keys the API itself reads or sets: `id`,
  `label`, `kind`, `risk`, `details`, `isEntry`, `isCrownJewel`, `userMarks`. Other fields come from the
  pipeline or the sample.
- **`GET /api/findings`**: array of open findings, each with a server-computed `lifecycle` (section 4). With a
  truthy `include_verified`: `{findings[], verified_findings[]}`. Findings closed by a re-scan appear only in
  `verified_findings`. Finding fields come from the pipeline (local) or the sample (showcase); main ones:
  `finding_id`, `rule_id`, `title`, `severity`, `resource_name`, `resource_type`, `resource_address`,
  `source_file`, `source`, `account_id`, `region`, `status`, `auto_apply_status`, `remediation_status`,
  `remediation`, `approved_at`, `route`, `gate_status`, `decision`, `m2_confidence`, `threshold_used`,
  `trust_record_id`, `privacy_receipt_id`, `diff`, `patch_ir`, `plain_diff`, `coverage_state`.
- **`GET /api/findings/{finding_id}`**: one open finding with `lifecycle`; 404 `{"error": "Finding not found"}`.
  Verified findings are not found here.
- **`GET /api/compliance`**: array of rule rows, rescored in memory on each call. Computed per scored rule (rules
  with `is_visibility_flag` are skipped): `failing_count` = `violations_count` = `open_count` (open findings),
  `failing_resources`, `not_rechecked_count`, `approved_open_count`, `verified_count`, `score_pct` (share of
  `checked_count` resources with no open finding; 100/0 when nothing was checked), `score_basis`, `status`
  (`PASS` | `WARNING` for one open finding | `FAIL`). Other fields (`rule_id`, `finding_ids`, `checked_count`,
  titles) pass through.
- **`GET /api/interdiction`**: the plan for `budget` (default 3, clamped 0..10): `budget`,
  `baseline_likelihood`, `residual_likelihood`, `joint_reduction`, `selected_findings[]`,
  `edges_interdicted[]`, `cost_spent`, `attacker_shortest_path_cost`, `baseline_path_cost`, `selected_fixes[]`,
  `pareto_curve[]`, `metric` (`modeled_exposure`). The internal `budget_table` is removed.
- **`GET /api/approvals`**: array of findings (with `lifecycle`) whose `auto_apply_status` is `NEEDS_APPROVAL`
  or `ESCALATED`.
- **`GET /api/tenant/status`**: the workspace tenant object, with snake_case and camelCase copies of each key
  (`org_name`/`orgName`, `aws_account_id`, `region`, `iam_role_arn`, `nodes_discovered`, `edges_discovered`,
  `rules_evaluated`, `dpdp_score`, `status`, `connected_at`, ...). Showcase adds `tenant_id`, `external_id`,
  `ollama_endpoint`, `sample: true`. Local agent before a scan: `{"status": "NO_SCAN", "region": null}`.
- **`GET /api/inventory`**: `rows[]` (resource rows: `resource_id`, `name`, `type`, `account_id`, `region`,
  `source`, `tags`, `data_class`, `source_file`, `address`, `kind`, `node_id`, `is_entry`, `is_crown_jewel`,
  `findings_count`, `risk`), `summary {by_type, by_account, by_region, by_source}` (counts; missing values
  count as `"unknown"`), `last_scan`, `warnings[]`, `coverage`, `coverage_summary`. Empty before the first scan.

`coverage_summary` (overview, inventory, scan summary) is `{overall, complete, partial, unreadable, gaps,
files_unreadable, skipped_targets}` from `local_engine.coverage.summarize`, or null when that module is missing.

### 3.3 Scans and scan jobs

| Method | Path | Modes | Token |
|---|---|---|---|
| POST | `/api/scan/terraform` | local | yes |
| POST | `/api/scan/tfplan` | local | yes |
| POST | `/api/scan/github` | local | yes |
| POST | `/api/scan/aws` | local | yes |
| POST | `/api/scan/rescan` | local | yes |
| GET | `/api/scan/{scan_id}/status` | local | yes |
| GET | `/api/scans` | local | yes |

**Request body** (validated by `_normalize_scan_params`; failures are 400 `{error}`). All kinds accept
`region` (string, default `ap-south-1`), `orgName`/`org_name` (workspace label) and `async` (bool).

| Kind | Fields |
|---|---|
| `terraform` | `directory` (string, required): folder on the agent's machine. |
| `tfplan` | `planPath`/`plan_path` (string) and/or `planJson`/`plan_json` (object printed by `terraform show -json`; must be an object). One is required; `planJson` wins when both are given. Optional `configDir`/`config_dir`. |
| `github` | `repoUrl`/`repo_url` (required). `http://` and `file://` are rejected by the API. The clone helper then accepts `https://`, `ssh://` and scp-style `user@host:path` only, rejects a leading `-`, whitespace and shell metacharacters, and needs `owner/repo` on github.com, gitlab.com and bitbucket.org. A GitHub `.../tree/<branch>/<path>` URL is split into branch and subpath. Optional `branch` (validated) and `subpath` (must exist inside the clone). The clone must contain `.tf` or `.tf.json` files. |
| `aws` | `profile`, `roleArn`/`role_arn`, `externalId`/`external_id`, `regions` (list, or comma-separated string; deduplicated), `targets` (list of `{profile?, roleArn?, externalId?, label?}`; each needs `profile` or `roleArn`). With no credentials the default AWS credential chain is used. If `regions` is given and `region` is not, the first region becomes the primary one. Engine builds that cannot scan several identities or regions ignore the extras and add a warning. |

**Responses**

- `async` true: 202 `{"scan_id", "state": "running"}`. The scan runs in a background thread; poll the status route.
- `async` false: the scan runs inside the request; 200 with the summary below.
- Only one scan runs at a time (sync or async): 409 `SCAN_IN_PROGRESS` with `active_scan_id` and `scan_id`.
- Scanner missing from this build: 500 `{error}`.
- Synchronous failures: `terraform`/`tfplan`: `FileNotFoundError`/`ValueError` give 400 `{error, scan_id}`, others
  500 (`"Terraform scan failed: ..."`). `github`: `ValueError`/`FileNotFoundError`/`RuntimeError` (including
  `git clone failed`) give 400, others 500. `aws`: an iam_guard block gives 403 `IAM_GUARD_BLOCKED` with
  `forbidden_permissions[]`; every other error gives 400 `"AWS scan failed: ..."`. Async failures are reported
  in the job status instead.

**Summary** (sync body, and `result` of a finished job): `success`, `scan_id`, `source_type` (`terraform` for
GitHub scans), `target`, `files_scanned[]`, `opa_used`, `findings_count`, `nodes_count`, `edges_count`,
`resources_count`, `m2_status`, `warnings[]`, `account_ids[]`, `regions[]`, `crown_jewel_source`, `rescan`
(true only when decisions were carried over), `rescan_of`, `carried_over`, `newly_verified`, `not_rechecked`,
`verified_count`, `coverage_summary`. GitHub adds `repo_url`, `branch`, `subpath`, `commit`; AWS adds
`account_id`, `identity`, `watchlist_warnings[]`.

**Side effects of a completed scan.** Runs the scanner (GitHub: `git clone --depth 1` into
`<data_dir>/repos/<slug>-<ms>`, left on disk; AWS: read-only API calls after the iam_guard permission check) and
the analysis pipeline (which may run OPA and call Ollama on localhost). Replaces the workspace (findings, graph,
compliance, interdiction, receipts, inventory, coverage, tenant) and saves it to `workspace_state`; adds a
`scan_history` row; stores the request parameters (including an inline `planJson`) in `scan_params` for re-scan;
appends one `remediation_decision` audit entry per finding (plus `auto_applied` where that route was taken) and
refreshes `approval_queue`; for AWS records the iam_guard result shown by `/api/local/doctor`. A re-scan of the
same source applies the carry-over rules in section 4. A failed scan adds a `scan_history` row with
`state: "failed"` and leaves the workspace unchanged.

- **`POST /api/scan/rescan`**: body `{async}`. Re-runs the saved last scan (kind and parameters) as a re-scan;
  `rescan_of` is the current scan id. 400 `NO_PREVIOUS_SCAN` when nothing is saved. Same responses as above.
- **`GET /api/scan/{scan_id}/status`**: `scan_id`, `state` (`running` | `done` | `failed`), `stage`, `progress`
  (0..1: scanner 0-0.4, pipeline 0.4-0.99, 1.0 when done), `counts {accounts, regions, resources, nodes, edges,
  findings}`, `warnings[]`, `error`, `error_code` (`IAM_GUARD_BLOCKED` | `SCANNER_UNAVAILABLE` | `INVALID_INPUT` |
  `SCAN_FAILED`), `forbidden_permissions[]`, `started_at`, `finished_at`, `source_type`, `target`, `rescan_of`,
  `result` (summary or null). Stages set by the API: `queued`, `clone`, `parse`, `auth_check`, `graph`, `gate`,
  `done`; other stage names (for example `remediate`) come from engine callbacks and are not listed in the API
  code. The last 50 jobs are kept in memory; older jobs, or jobs from before a restart, are answered from
  `scan_history` (latest 500 rows) with `result: null`, `warnings: []`, `error_code: null`. 404
  `SCAN_NOT_FOUND`.
- **`GET /api/scans`**: `{scans[], active[]}`. `scans` holds the 50 newest `scan_history` rows: `scan_id`,
  `scanned_at`, `source_type`, `target`, `findings_count`, `nodes_count`, `edges_count`, `state`, `error`,
  `finished_at`, `account_ids[]`, `regions[]`, `warnings_count`, `resources_count`, `rescan_of`. `active` lists
  running scan ids.

### 3.4 Approvals and remediation

| Method | Path | Modes | Token |
|---|---|---|---|
| POST | `/api/approvals/{finding_id}/approve` | both | yes |
| POST | `/api/approvals/{finding_id}/export-patch` | local | yes |
| POST | `/api/approvals/{finding_id}/open-pr` | local | yes |
| GET | `/api/approvals/{finding_id}/cli-fix` | local | yes |
| POST | `/api/findings/{finding_id}/remediate` | local | yes |
| GET | `/api/approval-queue` | both | yes |

None of these routes deploys a change. Approval, patch export and pull requests keep the finding open (section 4).

- **`POST .../approve`**. Body ignored. Sets `auto_apply_status` and `status` to `APPROVED` and `approved_at`,
  rescoring and saving the workspace; appends a `human_approved` audit entry (actor `reviewer`) and marks the
  approval-queue row `approved`. The current state is not checked: any open finding can be approved, and each
  call appends another audit entry. Response: `success`, `message`, `finding` (with `lifecycle`),
  `pending_count`. 404 `Finding not found`. In the showcase this changes the shared in-memory sample.
- **`POST .../export-patch`**. Body ignored. Calls `local_engine.remediation.export_patch_file`, which needs a
  `source_file` that is an existing `.tf` file (live AWS and sample findings are refused), a finding that is not
  escalated, and a supported rule (S3 encryption, public access, versioning, logging and lifecycle; security-group
  ingress; RDS encryption; CloudTrail/GuardDuty). Wildcard IAM, root MFA and data-residency rules are refused with
  a reason. Values ARGUS cannot know become new Terraform `variable` blocks. `applies_cleanly` is the result of
  `git apply --check` (false when git is missing). Writes `<data_dir>/exports/<finding_id>.patch`, sets
  `remediation_status: PATCH_EXPORTED` and `remediation {patch_path, applies_cleanly, updated_at}`. Response:
  `success`, `finding_id`, `patch_path`, `content` (patch text), `applies_cleanly`, `finding`, `message`.
  Errors: 404; 400 `{error, finding_id}` when no patch can be produced; 500 on helper failure. Builds without
  `local_engine.remediation` fall back to `hcl_writer.export_finding_patch` (`applies_cleanly` always false).
- **`POST .../open-pr`**. Body `{push: bool}` (default true). Needs git on PATH, a `source_file` committed in a git
  work tree (for GitHub scans that is the clone under `<data_dir>/repos/`, whose `origin` is the scanned URL), a
  non-escalated finding, and no uncommitted changes in the files the patch touches. Git operations: builds the
  commit on top of `HEAD` with a temporary index (`read-tree`, `apply --cached`, `write-tree`, `commit-tree`), so
  the checkout, index and current branch are not modified; creates branch `argus/fix-<finding_id>` (suffix `-2`,
  `-3`, ... if taken); with `push`, runs `git push origin` for that branch, then `gh pr create` if the GitHub CLI
  is installed and logged in (base: the current branch, else `origin/HEAD`, else `main`). On failure the new
  branch is deleted. Commits as `ARGUS Remediation <argus@localhost>` when no git identity is configured. Sets
  `remediation_status: PR_OPENED` when `gh` opened a pull request, otherwise `BRANCH_CREATED`, and
  `remediation {branch, commit, pushed, pr_url, compare_url, updated_at}`; appends a matching audit entry.
  Response: `success`, `branch`, `commit`, `pushed`, `pr_url` (null unless `gh` opened one), `compare_url`
  (GitHub remotes only, after a push), `message`, `finding`. Errors: 404; 400 `{error, finding_id, branch,
  message}`; 500 when the helper is missing.
- **`GET .../cli-fix`**. Returns `{finding_id, commands[], notes, supported}`: AWS CLI commands for a person to
  run against a live finding. Nothing is executed. Terraform findings return `supported: false` with a note.
  404; 400 when the commands cannot be built; 500 when the helper is missing.
- **`POST /api/findings/{finding_id}/remediate`**. Body ignored. Runs one finding through the tiered pipeline
  again (fix drafting, gate, M2 decision) using the scanner record kept from a scan in this process. Replaces the
  finding and its receipt, rescoring and saving the workspace; appends `remediation_decision` (and `auto_applied`
  when applicable) and refreshes the queue row. Response: `success`, `finding`, `outcome`, `trust_record`,
  `receipt`, `warnings`. Errors: 404; 409 `{error}` when the pipeline is not in this build or there is no scanner
  record ("run the scan again, then retry"); 500 `"Remediation failed (<Type>): ..."`.
- **`GET /api/approval-queue`**. `{items[], count, queued, escalated, autonomy}` for findings needing approval.
  `autonomy` is the trust status without the breaker. Each item: `finding_id`, `rule_id`, `title`,
  `resource_name`, `resource_type`, `resource_address`, `severity`, `source`, `account_id`, `region`,
  `auto_apply_status`, `tier_used`, `generator_model`, `gate_status`, `gate_checks`, `gate_reasons`,
  `plain_diff`, `diff`, `risk_delta`, `change_plan`, `m2_confidence`, `threshold_used`, `top_contributors`,
  `decision`, `decision_reasons`, `breaker_state`, `reason`, `privacy_receipt_id`, `trust_record_id`,
  `autonomy`, `certified`, `escalated`, `route`, `p_hat`, `privacy_receipt` (full receipt or null),
  `queued_at`, `queue_status`. Absent source keys are null.

### 3.5 Graph marks

| Method | Path | Modes | Token |
|---|---|---|---|
| GET | `/api/graph/marks` | local | yes |
| POST | `/api/graph/nodes/{node_id}/marks` | local | yes |

- **`GET /api/graph/marks`**: `{marks: {<node_id>: {crown_jewel: bool|null, entry: bool|null}}}`.
- **`POST .../marks`**. `node_id` is URL-decoded (encode ARNs). Body: `crown_jewel` and `entry`, each `true`,
  `false` or `null`; an omitted field keeps its current value; any other type gives 400 `"<field> must be true,
  false or null"`. Setting both to null removes the override. Writes `node_marks`, updates the node's
  `isCrownJewel`, `isEntry` and `userMarks` in the current graph and saves the workspace. If there is a live scan
  and saved scan parameters, it starts an async re-scan of that source with the marks. Response: `marks`,
  `rescan_scan_id` (or null), `message` (null when a re-scan started, otherwise why not).

### 3.6 Audit log

| Method | Path | Modes | Token |
|---|---|---|---|
| GET | `/api/audit-log?limit=&finding_id=&kind=` | both | yes |
| GET | `/api/audit-log/verify?seq=&hash=` | both | yes |
| GET | `/api/audit-log/checkpoint` | both | yes |
| GET | `/api/audit/export` | local | yes (`?argus_token=` accepted) |

The log is append-only and hash-chained: each entry's `hash` is SHA-256 of the compact JSON array
`[prev_hash, at, kind, finding_id, actor, payload_json]`, where `payload_json` is the payload serialised with
sorted keys; the first `prev_hash` is 64 zeros. Entry kinds written by the server: `remediation_decision`,
`auto_applied` (actor `argus-pipeline`), `human_approved`, `breaker_outcome` (actor `reviewer`),
`breaker_reset` (actor taken from the request), `audit_export` (actor `local-user`). The log is never reset by the
API.

- **`GET /api/audit-log`**: `{entries[], chain}`. Entries are newest first: `seq`, `at`, `kind`, `finding_id`,
  `actor`, `payload`, `prev_hash`, `hash`. `limit` defaults to 200 (non-integers become 200; the SQLite store
  clamps it to 1..5000). `finding_id` and `kind` filter exactly. `chain` is the verify result below.
- **`GET /api/audit-log/verify`**: re-hashes the whole chain. Intact: `{ok, entries, head, head_seq}`. Broken:
  `{ok: false, entries, broken_at}`. With `seq` and/or `hash`, adds `checkpoint {seq, hash, matches, reason}` and
  `ok` becomes `ok && matches`; both parameters must be given, otherwise `matches` is false. 400 when `seq` is not
  an integer or `hash` is not 64 lowercase hex characters.
- **`GET /api/audit-log/checkpoint`**: `{head_seq, head_hash, entries, chain_ok, taken_at, how_to_use}`, to be
  recorded somewhere this machine cannot change and later checked with `verify`.
- **`GET /api/audit/export`**: `application/zip` attachment `<scan_id>-dpdp-audit.zip`. It first appends an
  `audit_export` entry recording the checkpoint at that moment, so the export contains its own entry. ZIP
  contents: `audit_manifest.json`, `README.txt`, `scan_coverage.json` (when coverage exists), `audit_log.jsonl`,
  `audit_checkpoint.json`, `verify_audit_chain.py`, `findings.json`, `compliance_dpdp.json`,
  `privacy_receipts.json`, and per finding `patches/<id>.patch` (rebuilt without a git check) or
  `patches/<id>.preview.txt`. 500 when the exporter is not in the build.

### 3.7 Trust layer (M2 autonomy and drift breaker)

| Method | Path | Modes | Token |
|---|---|---|---|
| GET | `/api/trust/status` | both | yes |
| GET | `/api/trust-records/{record_id}` | both | yes |
| POST | `/api/trust/breaker/outcome` | local | yes |
| POST | `/api/trust/breaker/reset` | local | yes |

- **`GET /api/trust/status`**: `model_installed`, `model_sha256`, `model_version`, `certified`, `tau`,
  `bayes_cutoff`, `alpha`, `delta`, `cost_ratio`, `feature_spec_hash`, `autonomy` (`ON` | `OFF`), `banner` (null
  when certified, else `"Autonomous Apply: Disabled (Awaiting Certification)"`), `problems[]`, and `breaker
  {state, consecutive_bad, consecutive_good, trip_after, close_after, history[]}` (last 10 events) read from
  `<data_dir>/trust/drift_breaker.json`. If the trust layer is missing or fails: `{autonomy: "OFF", certified:
  false, banner, problems}`; an unreadable breaker reports `state: "OPEN"`.
- **`GET /api/trust-records/{record_id}`**: the trust record behind a decision, `{record_id, timestamp, decision,
  context}`. Records are kept in memory for scans run by this process (up to 5000) and are lost on restart. 404
  `"Trust record not found in this session"`.
- **`POST /api/trust/breaker/outcome`**: body `finding_id` (required, else 400), `ok`, `severe`, `note`
  (stored up to 200 characters). Records a person's verdict on an auto-applied change. Two consecutive bad
  outcomes, one `severe` outcome, or any bad outcome while `HALF_OPEN` opens the breaker; five consecutive good
  outcomes close it from `HALF_OPEN`. Writes `drift_breaker.json` and a `breaker_outcome` audit entry. Response
  `{success, breaker}`. 503 when the breaker module is missing.
- **`POST /api/trust/breaker/reset`**: body `by` (string, default `reviewer`, max 60 characters). Moves `OPEN` to
  `HALF_OPEN`; other states are unchanged, but a `breaker_reset` audit entry is always appended. Response
  `{success, breaker}`. 503 when missing.

### 3.8 Privacy receipts

| Method | Path | Modes | Token |
|---|---|---|---|
| GET | `/api/receipts` | both | yes |
| GET | `/api/receipts/{id}` | both | yes |

`/api/receipts` returns the workspace's receipt array. `/api/receipts/{id}` matches `receipt_id` or
`finding_id`; 404 `"Receipt not found"`. Receipt fields come from the pipeline or the sample (for example
`receipt_id`, `finding_id`, `timestamp`, `rule_id`, `projected_fields`, `tokens`, `scrub_result`, `tier_used`,
`leaked_to_network`).

### 3.9 Local setup, models and Ollama

| Method | Path | Modes | Token |
|---|---|---|---|
| GET | `/api/local/status` | local | no (reduced view without it) |
| GET | `/api/local/doctor` | local | yes |
| GET | `/api/local/scanner-role` | local | yes |
| GET | `/api/local/aws-profiles` | local | yes |
| GET | `/api/local/models/discovered` | local | yes |
| GET | `/api/local/models/pull-status` | local | yes |
| POST | `/api/local/models/import` | local | yes |
| POST | `/api/local/models/pull` | local | yes |
| POST | `/api/local/ollama/start` | local | yes |
| POST | `/api/local/dialog/folder` | local | yes |
| POST | `/api/local/dialog/file` | local | yes |

- **`GET /api/local/status`**. Token-exempt but still local-only (403 in the showcase). With a valid token:
  `runtime_mode`, `can_scan_local`, `opa_ready`, `opa_path`, `airlock_ready`, `t0_ready`, `gate_ready`, `ollama`,
  `discovered_ggufs[]`, `pull_status`, `aws_profiles[]`, `m2_status`, `exports_dir`, `sample_terraform_dir`,
  `recent_scans[]` (10 newest), `source_mode`, `data_source`, `last_scan`, `active_scans[]`. Without one, the
  reduced view keeps only `runtime_mode`, `can_scan_local`, `opa_ready`, `airlock_ready`, `t0_ready`,
  `gate_ready`, `ollama` (flags, `version`, `base_model`, and `models: []`), `m2_status`, `data_source` and
  `auth_required: true`. Either way the server probes Ollama (up to about 1.5 s) and scans folders for `.gguf`
  files.
- **`GET /api/local/doctor`**: `{checks[], generated_at}`; each check is `{id, label, state, detail, action}` with
  `state` in `ok`/`warn`/`error`/`info` and `action` null or `{kind, label, value?}` (`kind`: `open_url`,
  `setup_model`, `start_ollama`, `scan`). Check ids, in order: `engine`, `opa`, `ollama`, `m2`, `source`,
  `aws_identity`, `disk`.
- **`GET /api/local/scanner-role`**: `external_id`, `policy_json` (string or null), `template_yaml`,
  `deploy_command`, `stackset_command`, `role_arn_hint`, `role_name` (`ArgusScannerRole`), `stack_name`
  (`ArgusScanner`), `template_path`, `stackset_template_path`. Creates `<data_dir>/external_id` (a UUID) on first
  use and copies the CloudFormation templates into `<data_dir>/exports/`. It runs no AWS command. 500
  `"Scanner role template unavailable: ..."`.
- **`GET /api/local/aws-profiles`**: `{profiles[]}`: profile names from `~/.aws/credentials` and `~/.aws/config`
  (names only).
- **`GET /api/local/models/discovered`**: `{ggufs[], ollama, pull_status}`. A GGUF entry is `{name, path,
  size_bytes, size_gb, suggested_model_name}`; folders searched include `ARGUS_MODELS_DIR`,
  `<data_dir>/models`, the executable and bundle folders, the working directory, `~/Downloads`, `~/Desktop`,
  `~/Documents/ARGUS`, `~/ARGUS`, `~/models`, and on Windows `C:\ARGUS` and `D:\ARGUS`. `ollama` is `{running,
  endpoint, version, models[], argus_sft_ready, argus_rft_ready, base_model, base_model_ready,
  ollama_installed, error}`.
- **`GET /api/local/models/pull-status`**: the single process-wide pull state: `active`, `model`, `status`,
  `completed_bytes`, `total_bytes`, `percent`, `success`, `error`, `started_at`, `finished_at`.
- **`POST /api/local/models/import`**: body `ggufPath`/`gguf_path` (path on the agent's machine),
  `modelName`/`model_name` (default `argus-m1-sft`; must match `^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,200}$`),
  `baseModel`/`base_model` (default `qwen3.5:4b`, used as the Modelfile template). May start `ollama serve`,
  writes `<data_dir>/modelfiles/Modelfile.<name>`, runs `ollama create` (300 s timeout). Response `{success,
  model_name, gguf_path, modelfile_path, template_source, stdout}`. 400 for a missing file, a non-`.gguf` file or
  an invalid name; 500 for other errors (Ollama CLI missing, `ollama create` failed).
- **`POST /api/local/models/pull`**: body `model`/`modelRef` (an `ollama pull ` or `ollama run ` prefix and quotes
  are stripped; same name pattern) and `endpoint` (default `http://127.0.0.1:11434`; any URL is accepted and the
  agent sends HTTP requests to it). Starts Ollama if installed and not running. 202 with the pull state; when a
  pull is already active, 202 with the current state and `already_running: true`. A background thread streams
  `POST <endpoint>/api/pull`. The tags `argus-m1`, `argus-m1-sft`, `argus-m1-rft`, `argus-m1-rft-v2` are not
  pulled from a registry: the worker checks whether they are installed or registers a matching local GGUF, else
  reports an error. 400 invalid tag; 503 Ollama not running; 500 otherwise.
- **`POST /api/local/ollama/start`**: body `endpoint` (default as above). Starts a detached `ollama serve` when
  Ollama is installed but not reachable, waiting up to 8 s. 200 `{success, ollama}`; 503 `{error, ollama}` if it is
  still not running; 500 on exceptions.
- **`POST /api/local/dialog/folder`** and **`/file`**: body `initialDir`/`initial_dir`. Opens a native folder
  picker, or a `.gguf` file picker, on the desktop of the machine running the agent and blocks until it closes
  (180 s limit on Windows; tkinter elsewhere when `DISPLAY` is set). Response `{selected, cancelled}` where
  `cancelled` is `selected == null`. `selected` is also null when `ARGUS_HEADLESS=1`, another dialog is open, or
  there is no display. 500 on exceptions.

### 3.10 Showcase-only sample routes

| Method | Path | Modes | Token |
|---|---|---|---|
| POST | `/api/pipeline/run` | showcase | n/a |
| POST | `/api/pipeline/reset` | showcase | n/a |
| POST | `/api/tenant/connect` | showcase | n/a |

In `local_agent` all three return 403 `SAMPLE_ONLY` (after the token check), because they would mix fictional
data into a real workspace. In the showcase they change the shared in-memory workspace.

- **`POST /api/pipeline/run`**: body `scenario`: `encryption` | `public` | `admin` | `logging` (default and
  fallback `encryption`). Runs one fictional finding through six stages: sample load, privacy airlock (throwaway
  vault), precomputed attack path, fix drafting (`argus-m1-sft` via `remediate.local_model` if importable, else a
  template), OPA gate (if available), illustrative diff. Stage `status` is `SUCCESS`, `NOT_RUN`, `PASSED`,
  `REJECTED` or `ESCALATED`; missing components report `NOT_RUN`. Inserts or replaces the sample finding
  (`NEEDS_APPROVAL`, or `ESCALATED`) and its receipt. Response: `success`, `runtime_mode`, `scenario`, `title`,
  `rule_id`, `sample: true`, `gate_status`, `generator`, `total_latency_ms`, `stages[]` (`stage`, `name`,
  `status`, `latency_ms`, `details`, plus `patch_ir` or `hcl_diff` on stages 4 and 6), `patch_ir`, `diff {before,
  after}`, `receipt`.
- **`POST /api/pipeline/reset`**: restores the sample workspace and clears the approval queue and trust records
  (not the audit log). Response `{success, message, overview}`.
- **`POST /api/tenant/connect`**: body `orgName` (max 80 characters) and `region` (camelCase or snake_case).
  Returns a relabelled copy of the sample tenant (`sample: true`) to the caller only; shared state is not changed
  and nothing the visitor typed is stored. It connects to nothing. Response `{success, message, tenant}`.

### 3.11 Paths outside `/api`

| Method | Path | Behaviour |
|---|---|---|
| GET, HEAD | `/downloads/files/{name}` | Streams `releases/files/<name>`. `name` must be a bare file name (400 `"Invalid release filename"`); 404 if absent. `application/zip` or `application/octet-stream`, `Content-Disposition: attachment`, `Cache-Control: public, max-age=300`. No token; the Host check applies in `local_agent`. |
| GET | `/previews/{file}` | Serves a file under `dashboard/previews/` as `text/html` (path traversal refused); otherwise falls through to the SPA. |
| GET | anything else | A file from `dashboard/dist`, else `index.html` (SPA routing). In `local_agent`, `index.html` carries the session token (section 2); 404 JSON `"Dashboard build missing"` if it does not exist. |
| OPTIONS | any | 204 with CORS headers (section 2). |

## 4. Lifecycle and statuses

**`auto_apply_status`** (review state): `NEEDS_APPROVAL` (route `queued`), `ESCALATED` (route `escalated`),
`APPLIED` (route `auto_applied`), `APPROVED` (set by `approve`). `status` mirrors it (`NEEDS_REVIEW`, `ESCALATED`,
`APPLIED`, `APPROVED`).

**`remediation_status`** (what was produced): `null`; `APPLIED` (set by the pipeline on the `auto_applied`
route); `PATCH_EXPORTED` (export-patch); `PR_OPENED` (open-pr with a pull request URL); `BRANCH_CREATED` (open-pr without one, e.g. `push: false` or no `gh`); `VERIFIED` (only on
entries in `verified_findings`, set by a re-scan). Details of the last action are in `remediation`.

**`lifecycle`** is computed by `finding_lifecycle()` and added to findings returned by `/api/findings`,
`/api/findings/{id}`, `/api/approvals` and the approve/export/PR responses:

| Condition (first match) | `lifecycle.label` | `verification.rescan` |
|---|---|---|
| `remediation_status == VERIFIED` | Fixed (confirmed by re-scan) | `confirmed` |
| `coverage_state == not_rechecked` | Open (last re-scan could not check it) | `not_rechecked` |
| `PR_OPENED` | Pull request opened, awaiting verification | `pending` |
| `BRANCH_CREATED` | Fix branch created, awaiting verification | `pending` |
| `PATCH_EXPORTED` | Patch exported, awaiting verification | `pending` |
| `auto_apply_status` `APPROVED` or `APPLIED` | Approved, awaiting verification | `pending` |
| `auto_apply_status == ESCALATED` | Escalated for expert review | `pending` |
| otherwise | Open, needs review | `pending` |

`lifecycle.state` is `closed` only when `remediation_status` is `VERIFIED`; otherwise `open`.
`lifecycle.verification.gate` is `passed`, `failed` or `not_run` (from `gate_status`; a check of the drafted fix,
not of the deployed system). `verification.patch` is `validated` (exported or PR'd and `applies_cleanly`),
`exported_unvalidated`, or `not_exported`.

Approval, patch export and pull requests record decisions; ARGUS does not deploy changes. They leave the
finding open and do not change compliance scores. Only a re-scan closes a finding. On a re-scan of the same
source (same scan key: directory, plan path, repo/branch/subpath, or AWS identities and regions):

- A finding the re-scan still reports keeps its `APPROVED`/`APPLIED` decision, `approved_at`,
  `remediation_status` and `remediation`, and stays open.
- A finding it no longer reports is closed only if the re-scan's coverage shows the resource and control were
  read (`local_engine.coverage.absence_is_evidence`). If a person had acted on it (approved, applied, patch
  exported or PR opened) it moves to `verified_findings` with `remediation_status: VERIFIED`,
  `previous_remediation_status`, `verified_at`, `verified_by_scan_id`, `verification_evidence`. If nobody acted
  on it, it is dropped without a verified record.
- Without that coverage evidence it stays open with `coverage_state: "not_rechecked"`, `coverage_reason` and
  `last_seen_scan_id` (its id gets a `-prev` suffix if the new scan reuses it).
- Earlier verified entries are kept unless the finding reappears.
- A scan of a different source clears `verified_findings` and carries nothing over; a re-scan request that reads
  a different source adds a warning saying so.

Other state values: scan job `state` `running`/`done`/`failed`; approval-queue `queue_status` `pending`/`approved`;
finding `route` `auto_applied`/`queued`/`escalated`; breaker `CLOSED`/`OPEN`/`HALF_OPEN`.

## 5. Inconsistencies found while writing this reference

Fixed on the same branch (with regression tests in `tests/test_audit_chain.py`, `tests/test_scan_jobs_api.py`
and `tests/test_backend_api.py`):

- `GET` on an unknown `/api/...` path now returns a JSON `404 NOT_FOUND` instead of the dashboard page.
- `approve`, `GET /api/findings/{id}` and `GET /api/receipts/{id}` URL-decode the id like the other routes.
- `breaker/outcome` parses `ok` and `severe` with `_as_bool`, so the string `"false"` is false.
- `open-pr` sets `PR_OPENED` only when a pull request URL exists; otherwise `BRANCH_CREATED`
  ("Fix branch created, awaiting verification").
- Export-patch and open-pr append `patch_exported` / `pr_opened` / `branch_created` audit entries.
- `POST /api/findings/{id}/remediate` treats the new draft as needing a new review: an earlier approval or export
  does not carry over, the queue row returns to `pending`, and a `redrafted` audit entry records the previous state.
- `/api/audit-log/verify` returns `400` when only one of `seq` and `hash` is given.
- `/api/audit/export` before any scan names the file `no-scan-dpdp-audit.zip`.
- `/api/tenant/connect` stores nothing a visitor types and says it only relabels the sample.
- The doctor `source` check no longer says sample data is shown before a scan.
- `/api/local/models/pull` and `/api/local/ollama/start` accept only loopback endpoints (`400` otherwise).
- An unexpected exception in any handler now returns a JSON `500 INTERNAL_ERROR` (with a short `detail` in the
  local agent) instead of closing the connection.
- POST bodies larger than 64 KiB (hosted preview) or 64 MiB (local agent) get `413 BODY_TOO_LARGE` unread.

Still open:

- `remediate` reports "pipeline unavailable" as 409; the breaker routes report the same situation as 503.
- `/api/health` `ollama_available` means the Ollama client module imported, not that Ollama is running
  (use `/api/local/status` for that).
- Overview `waiting_findings` entries carry no `lifecycle` field.
- Clones made for GitHub scans are not deleted after a successful scan.

## 6. Endpoints without a dashboard caller

Cross-checked against `dashboard/src/api/index.ts` and every other file under `dashboard/src`.

Not called anywhere in the dashboard:

- `GET /api/approval-queue`
- `GET /api/audit-log`, `GET /api/audit-log/verify`, `GET /api/audit-log/checkpoint`
- `GET /api/trust/status`, `GET /api/trust-records/{record_id}`
- `POST /api/trust/breaker/outcome`, `POST /api/trust/breaker/reset`
- `POST /api/findings/{finding_id}/remediate`
- `GET /previews/{file}`

Wrapped in `index.ts`, but the wrapper is never called by a page or component:

- `GET /api/findings/{finding_id}` (`getFinding`), `GET /api/approvals` (`getApprovals`),
  `GET /api/receipts/{id}` (`getReceipt`), `GET /api/tenant/status` (`getTenantStatusApi`).
- The synchronous wrappers `scanTerraformApi`, `scanAwsApi` and `scanGithubRepoApi`. The scan routes themselves
  are used through `startScanJob` with `async: true`.

`GET /api/audit/export` is used as a link (`getAuditExportUrl`, token in `?argus_token=`), and
`/downloads/files/{name}` through the `download_url` values returned by `/api/releases`.
