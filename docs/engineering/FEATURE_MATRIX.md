# Feature matrix

What each feature does in the two runtime modes, how complete it is, and what tests it.
Status: **Done** (works and is tested), **Partial** (works with stated limits), **Deferred** (waits on a decision),
**Not built**. Request-level detail is in [docs/api/INTEGRATION_MATRIX.md](../api/INTEGRATION_MATRIX.md).

## Scanning and analysis

| Feature | Local agent | Hosted preview | Status | Tests |
|---|---|---|---|---|
| Terraform folder scan (HCL) | Yes | No | Done | `tests/test_scan_jobs_api.py`, `tests/test_readme_walkthrough.py` |
| Git repository scan (https / ssh / git@; `file://` and `http://` refused) | Yes | No | Done | `tests/test_scan_jobs_api.py` |
| Terraform plan JSON scan (`terraform show -json`) | Yes | No | Done | `tests/test_scan_jobs_api.py` |
| Live AWS scan: SSO/CLI profile or role + ExternalId; several accounts and regions | Yes | No | Partial: tested with botocore stubs; no recorded run on a real multi-account sandbox | `tests/test_scan_jobs_api.py` |
| IAM guard (screens the scan identity before any read) | Yes | No | Done | `privacy/tests` |
| Scan coverage table (account, region, collector, control state) | Yes | No | Done | `tests/test_scan_jobs_api.py`, `tests/e2e` |
| Scan jobs with progress, history and re-scan | Yes | No | Done | `tests/test_scan_jobs_api.py` |
| Inventory (what was scanned) | Yes | No | Done | `tests/e2e` |
| Attack graph and Personalized PageRank | Yes | Sample | Done | `risk/tests` |
| Crown-jewel / entry-point marks (persisted, trigger re-scan) | Yes | No | Done | `tests/test_scan_jobs_api.py` |
| Interdiction fix plan with budget slider (modeled exposure, leave-one-out attribution) | Yes | Sample | Done | `prioritize/tests`, `tests/` |

## Remediation and review

| Feature | Local agent | Hosted preview | Status | Tests |
|---|---|---|---|---|
| Privacy Airlock (projection, tokens, scrubbing, leak check, receipts) | Yes | Sample receipts | Done (Presidio optional) | `privacy/tests` |
| T0 templates | Yes | Sample | Done | `tests/` |
| T1 local model via Ollama | When installed | No | Partial: real-model tests manual; model management awaiting Stage 2 approval | `tests/` with stubs |
| T2 remote model (opt-in) | When `ARGUS_T2_ENABLED=true` | No | Done; off by default | `tests/` (no socket when off) |
| T3 escalation | Yes | Sample | Done | `tests/` |
| Verification gate (OPA + graph + intent + principal) | Yes | Sample | Done | `tests/`, `opa test policy/` |
| M2 confidence / automatic application | Off | Off | Deferred: not certified | `ml/train_m2/tests` |
| Approve (stays open) | Yes | Sample | Done | `tests/`, `tests/e2e`, walkthrough |
| Export `.patch` (validated with `git apply --check`) | Yes | No | Done | walkthrough, `tests/test_scan_jobs_api.py` |
| Open pull request (user's own git and `gh`) | Yes | No | Done | `tests/test_scan_jobs_api.py` |
| Copy AWS CLI fix (ClickOps findings) | Yes | No | Done | `tests/test_scan_jobs_api.py` |
| Re-scan verifies with coverage | Yes | No | Done | walkthrough, `tests/test_scan_jobs_api.py` |

## Evidence and compliance

| Feature | Local agent | Hosted preview | Status | Tests |
|---|---|---|---|---|
| DPDP rule status (Rules 6, 6a, 7, 8; Rule 15 visibility flag) | Yes | Sample | Done; technical proxies, not certification | `tests/`, `policy/` |
| Privacy receipts page | Yes | Sample | Done | `tests/e2e` |
| Audit log hash chain, checkpoint and verify endpoints | Yes | No | Done | `tests/test_audit_chain.py` |
| Audit ZIP export with standalone verifier | Yes | No | Done | `tests/test_audit_chain.py` |

## Product shell

| Feature | Local agent | Hosted preview | Status | Tests |
|---|---|---|---|---|
| Session token, Host check, CORS rules | Yes | n/a | Done | `tests/test_hybrid_engine.py`, `tests/test_audit_chain.py` |
| Empty start, loading, "No scan yet", error states | Yes | n/a | Done | `tests/e2e` |
| Setup and health checks (`/setup`) | Yes | No | Done | `tests/` |
| Scanner-role templates and setup page | Yes | Docs only | Done | `tests/test_scanner_role_templates.py`, CI cfn-lint / cfn-guard |
| Pipeline walkthrough (fictional scenarios) | Explanation only | Yes | Done | `tests/test_hybrid_engine.py` |
| Architecture, Docs, Results, Downloads pages | Yes | Yes | Done | `tests/test_backend_api.py` |
| Onboarding tour | Yes | Yes | Done | manual |
| Windows desktop app (tray, installer) | Yes | — | Partial: not code-signed | `ARGUS.exe --smoke-test` (`local_engine/desktop_main.py`) |
| macOS / Linux packages, Docker image for the agent | — | — | Not built | — |
| Accounts, billing, multi-user | — | — | Not built (single-user local tool) | — |
