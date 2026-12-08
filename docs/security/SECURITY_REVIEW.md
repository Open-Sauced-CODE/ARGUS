# Security review

Review of the `release/production-readiness` branch (December 2026), done by reading the code and running
the test suites. It covers the local agent, the hosted preview, the scanner role, the privacy layer, the audit
log, CI and the developer tooling. It is an internal engineering review, not a penetration test or a
certification. How to report a vulnerability: [SECURITY.md](../../SECURITY.md).

## 1. What we protect

| Asset | Where it lives | Why it matters |
|---|---|---|
| Cloud configuration and topology (ARNs, account IDs, policies, network rules) | Agent memory and SQLite state (`%LOCALAPPDATA%\ARGUS\argus_state.db` or `ARGUS_DATA_DIR`) | The map an attacker would want |
| AWS credentials | The user's own AWS CLI / SSO cache; ARGUS never stores keys | Read access to the account |
| Real identifiers behind airlock tokens | Vault (`privacy/vault`, Fernet-encrypted SQLite, key file in the user profile) | Re-identification of what models saw |
| Audit log | SQLite, hash-chained; exported ZIPs | Evidence for reviewers |
| The user's repositories | Local clones; pull requests use the user's git and `gh` credentials | Write access to code |

## 2. Trust boundaries

1. **Browser ↔ local agent.** Any web page the user visits can try to reach `127.0.0.1`. The agent must answer only its own dashboard.
2. **Agent ↔ AWS.** Read-only, short-lived credentials; ARGUS must not read data-plane content.
3. **Agent ↔ models.** A local model (T1) on the same machine; an optional remote model (T2) off the machine.
4. **Hosted preview ↔ the internet.** Public, shared by every visitor, fictional data only.
5. **CI ↔ third-party downloads.** OPA, cfn-guard, Python and npm packages.

## 3. Controls and evidence

| Threat | Control | Evidence |
|---|---|---|
| A malicious web page drives the agent (CSRF, DNS rebinding) | Per-launch session token on every `/api/*` route except `/api/health` and a trimmed `/api/local/status`; `Host` must be loopback (or `ARGUS_ALLOWED_HOSTS`); CORS only for loopback origins (token still needed) and configured portal origins on the status probe; agent binds `127.0.0.1` | `backend/api_server.py` `_local_access_guard`, `_cors_origin`; `tests/test_hybrid_engine.py`, `tests/test_audit_chain.py` |
| Clickjacking of the agent's page | `X-Frame-Options: DENY`, `frame-ancestors 'none'`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` on the token-bearing page | `_send_local_index` |
| Command injection through scan inputs | Every subprocess call (`git`, `gh`, `ollama`, `opa`) passes an argument list, never a shell; repository URLs limited to `https://`, `ssh://`, `git@`; `file://` and `http://` refused | `local_engine/repo_manager.py`, `_normalize_scan_params`; `tests/test_scan_jobs_api.py` |
| Scanner reads customer data | Scanner role with an explicit 37-action metadata allowlist that equals the scanner's boto3 calls (test-enforced) plus an explicit Deny on data-plane reads; IAM guard screens the identity before any read | `deploy/aws/`, `tests/test_scanner_role_templates.py`, `privacy/iam_guard.py` |
| Role assumed by the wrong principal (confused deputy) | Trust limited to the customer's own account, `aws:PrincipalArn` (ArnLike) and `sts:ExternalId`; 1-hour sessions; cfn-guard rules in CI | `deploy/aws/rules/argus-scanner-role.guard` |
| Secrets or identifiers reach a model | Airlock projects rule-declared fields, tokenises identifiers (HMAC), scrubs secrets and PII (regex; Presidio when installed), leak-checks the result and writes a receipt; T2 off unless `ARGUS_T2_ENABLED=true`, and then gets only airlock output | `privacy/`, `remediate/remote_opt/`; `privacy/tests` |
| A drafted fix widens access or deletes resources | Verification gate: OPA policy, modeled graph exposure, intent check, no-new-principal check; human approval for every fix; ARGUS never applies changes | `verify/gate.py`; `tests/` |
| Approval mistaken for remediation | Findings stay open until a covered re-scan | `tests/test_readme_walkthrough.py`, `tests/e2e` |
| Audit log rewritten by someone with database access | Hash chain plus an external checkpoint; export carries a standalone verifier | `tests/test_audit_chain.py` |
| Tampered CI tools | OPA and cfn-guard downloaded at pinned versions with SHA-256 checks; workflow `permissions: contents: read` | `.github/workflows/tests.yml` |

## 4. Findings fixed on this branch

| ID | Severity | Finding | Fix | Regression test |
|---|---|---|---|---|
| SR-01 | High | The hosted preview stored whatever a visitor typed in the connect dialog (organisation, AWS account ID, role ARN, ExternalId) in shared memory and showed it to every later visitor; the dialog also sent a made-up default role ARN. | `/api/tenant/connect` returns a relabelled copy and stores nothing; inputs are length-limited; the dashboard sends only the label and region. | `tests/test_backend_api.py::test_tenant_connect_and_status` |
| SR-02 | Medium | Request bodies were read in full whatever `Content-Length` claimed, so one request could exhaust the preview's memory. | Bodies over 64 KiB (preview) or 64 MiB (agent, for inline plans) get `413` without being read. | `tests/test_backend_api.py::test_oversized_request_body_is_refused_unread` |
| SR-03 | High | In the local agent, `/api/pipeline/run` wrote fictional findings into the real workspace (they reached the approval queue) and `/api/pipeline/reset` replaced a real scan with the sample. | Sample-only routes answer `403 SAMPLE_ONLY` in the agent. | `tests/test_hybrid_engine.py` |
| SR-04 | High | `docker-compose.yml` published Neo4j on all interfaces with a fallback password; `seed_neo4j.py` had a default password. | Loopback-only ports; password required from `.env`; no defaults. | manual (`docker compose config` fails without `NEO4J_PASSWORD`) |
| SR-05 | Medium | The EC2 deploy script disabled SSH host-key checking. | `StrictHostKeyChecking=yes` against a pinned `packaging/ec2_known_hosts`; key and host overridable by environment. Script edited, not run. | PowerShell parse check |
| SR-06 | High | Scanner-role templates attached `SecurityAudit` / `ViewOnlyAccess` (far broader than needed), trusted the account root without narrowing, and were never committed (`.gitignore` matched `deploy/aws/`). | Explicit allowlist, deny list, ArnLike + ExternalId trust, 1-hour sessions; templates tracked; cfn-lint and cfn-guard in CI. | `tests/test_scanner_role_templates.py`, `tests/test_scan_jobs_api.py` |
| SR-07 | Medium | The audit hash chain could be rebuilt by anyone with database access, undetected. | External checkpoint and verify endpoints; self-verifying export; exports are logged. | `tests/test_audit_chain.py` |
| SR-08 | Medium | `/api/health` claimed `zero_data_egress_enforced: true` and listed models as active whatever was installed; approval produced a privacy receipt without running the airlock. | Health reports what is running and states data handling as behaviour; receipts come only from the airlock. | `tests/test_backend_api.py::test_api_health` |
| SR-09 | Low | `.env.example` documented `T2_REMOTE_LLM_ENABLED`, which nothing reads (the real switch is `ARGUS_T2_ENABLED`). | `.env.example` lists only variables the code reads, each with its source file. | review |

## 5. Residual risks

| ID | Risk | Rating | Notes and recommendation |
|---|---|---|---|
| RR-01 | Local state is not encrypted at rest; the vault key is a file next to the vault in the user profile. | Medium | Relies on OS account isolation. Recommend DPAPI / Keychain for the vault key and optional SQLCipher. |
| RR-02 | Anything that runs as the user (malware, a malicious browser extension on the agent's page) can read the session token. | Accepted | Out of scope: such an attacker already has the user's AWS and git credentials. |
| RR-03 | The hosted preview is plain HTTP on an IP address, with no rate limiting; any visitor can reset the shared sample. | Medium | Holds no real data. Put it behind TLS and a CDN with rate limits when deployment changes are allowed (KNOWN_ISSUES K-05, K-19). |
| RR-04 | The Windows installer is not code-signed. | Medium | Users cannot verify the publisher; publish SHA-256 sums until signing is in place (K-03). |
| RR-05 | No automated dependency or secret scanning (Dependabot, `pip-audit`, `npm audit`, gitleaks) and no SBOM. | Medium | Add to CI; generate a CycloneDX SBOM per release. |
| RR-06 | The IAM guard cannot see SCPs, permission boundaries or session policies fully. | Low | It is a screening layer; the role policy is the control (TD-07). |
| RR-07 | Without Presidio the airlock uses regex scrubbers only, which can miss free-text personal data. | Low | Projection keeps only rule-declared fields, so free text rarely reaches a prompt; install Presidio for defence in depth. |
| RR-08 | T2, when enabled, sends airlock output to a third party; tokens preserve structure. | Low (opt-in) | Documented; requires `ARGUS_T2_ENABLED=true`; receipts mark `leaked_to_network`. |
| RR-09 | Opening a pull request uses the user's `gh` credentials on the user's repository. | Low | Requires an explicit confirmation in the UI; ARGUS pushes only its own branch. |

## 6. How to re-run the checks

```bash
pytest tests -q                         # API, access control, scanner role, audit chain, walkthrough
pytest privacy/tests -q                 # airlock, vault, IAM guard
opa test policy/ -v
cfn-lint deploy/aws/argus-scanner-role.yaml deploy/aws/argus-scanner-stackset.yaml
cfn-guard validate -r deploy/aws/rules/argus-scanner-role.guard -d deploy/aws/argus-scanner-role.yaml -d deploy/aws/argus-scanner-stackset.yaml
```
