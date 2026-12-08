# Production readiness report

Branch `release/production-readiness`, December 2026. Evidence-based: every "ready" statement points to a test,
a command or a file. Open items are tracked in [KNOWN_ISSUES.md](../engineering/KNOWN_ISSUES.md).

## Verdict

**Not ready for a general commercial launch. Technically ready for supervised pilots with design partners once the
licence (K-01) allows customers to run it.**

The core product works end to end and is tested: scan → plan → reviewed fix → export → re-scan verification →
evidence, with honest states and no sample data in real workspaces. What blocks a launch is mostly outside the
code: the licence forbids running the software, the model licence is unverified, the installer is unsigned, and
there are no legal pages or support channel. These need owner decisions, legal review or paid infrastructure and
were not fabricated.

## Evidence (latest local runs: Windows 11, Python 3.14, Node 26; CI uses Python 3.13 and Node 20)

| Check | Result |
|---|---|
| `opa test policy/` | 39 / 39 pass |
| `ARGUS_REQUIRE_OPA=1 pytest tests` | 257 passed; 4 skipped (browser E2E, run separately) |
| `pytest risk/tests privacy/tests prioritize/tests ml/tests/test_contracts_doc.py` | 273 passed, 8 skipped (optional dependencies / live checks) |
| `ARGUS_E2E=1 pytest tests/e2e` (Microsoft Edge) and the desktop packaging smoke test | 4 / 4 and 1 / 1 pass |
| README walkthrough (`tests/test_readme_walkthrough.py`) | Pass: 12 findings → approve → export → `git apply` → re-scan → 10 findings, 1 verified |
| Dashboard `tsc --noEmit`, `vite build` | Pass (one bundle-size warning, K-14) |
| `cfn-lint` on both templates | Clean |
| `cfn-guard test` and `validate` | Pass |
| GitHub Actions (Linux runners, Python 3.13, Node 20) | All four jobs pass: run 48093226031 on commit `a49220b`. The first runs failed; the fixes are in the changelog |

## Assessment by area

| Area | Status | Notes |
|---|---|---|
| Product completeness | Good for the core loop | All journeys in [PRODUCT_OVERVIEW.md](../product/PRODUCT_OVERVIEW.md) work. No multi-user accounts, billing or SaaS backend (not in scope for a local tool). |
| Customer onboarding | Adequate | Installer, Setup page with health checks, scanner-role templates with exact commands, first scan needs no AWS. Unsigned installer adds friction (K-03). |
| User experience | Good | Loading, empty, error and stale states on every local page; finding states explain what happens next; visual identity unchanged. No formal accessibility audit (manual checks only). |
| Feature reliability | Good | Approval/verification semantics tested at API, walkthrough and browser level; coverage prevents false "verified". Live AWS tested with stubs only (K-18). |
| Data integrity | Good | SQLite state; findings stay open until a covered re-scan; audit hash chain with external checkpoint and standalone verifier. |
| Security | Good, with residual risks | Token + Host + CORS on the agent; read-only scanner role with test-enforced allowlist; airlock; body caps; see [SECURITY_REVIEW.md](../security/SECURITY_REVIEW.md). No automated dependency or secret scanning yet. |
| Privacy | Good | Analysis on the customer's machine; remote model off by default; receipts; preview stores nothing visitors type. No privacy policy document yet (K-04). |
| Maintainability | Fair | Well-tested modules, but `backend/api_server.py` is a single ~5,000-line handler; docs now map every route. |
| Performance | Adequate | MILP mean solve 35.3 ms on benchmark graphs; walkthrough scan in seconds. No load testing (single-user tool). |
| Deployment readiness | Partial | Windows build script with smoke test; run-from-source on any OS. No macOS/Linux package or Docker image (K-16); preview on HTTP/IP (K-05). |
| Monitoring | Minimal | Local logs in the data directory; scan history and audit log in the app. No crash reporting (deliberately: no telemetry). Preview: systemd status only. |
| Documentation | Good | README with tested walkthrough; product, architecture, API, user, deployment, testing, security docs; Word document generated from them. |
| Testing | Good | Unit, API, policy, infrastructure, walkthrough and browser suites; CI runs all of them on Linux and passes. Real-model and real-AWS tests are manual (K-17, K-18). |
| Operational requirements | Not started | No support process, SLA, incident response runbook or release cadence. |
| Software licensing | **Blocker** | Proprietary "all rights reserved" licence forbids use (K-01); fine-tuned model licence unverified (K-02). |
| Third-party dependencies | Adequate | Main dependencies use permissive licences (Apache-2.0, MIT, BSD); versions pinned for CI. No SBOM or licence audit has been run. |
| Customer support readiness | Not started | Troubleshooting guide exists; no support channel (K-04). |

## Outstanding items by priority

### P0 — launch blockers (owner decisions)

| ID | Item | Needs |
|---|---|---|
| K-01 | Licence forbids customers from running the software | Commercial EULA / evaluation licence (legal) |
| K-02 | Fine-tuned model licence unverified | Licence review of base model and training data |

### P1 — high priority

| ID | Item | Needs |
|---|---|---|
| K-03 | Installer not code-signed | Code-signing certificate (paid) |
| K-04 | No privacy policy, terms, support channel | Legal drafts, support address |
| K-05 | Hosted preview on plain HTTP and a bare IP | Domain + TLS; deployment currently frozen |
| K-06 | Model management awaiting approval | Owner review of [MODEL_MANAGEMENT_PROPOSAL.md](../ai/MODEL_MANAGEMENT_PROPOSAL.md) |
| K-07 | Private vulnerability reporting not enabled | Repository setting |
| K-10 | M2 not certified (no automatic fixes) | Research; by design until then |
| K-22 | Model trust is name-based; release digests are not checked at run time | Digest-pinned catalogue from the Stage 2 proposal (needs approval) |

All P0 and P1 items that engineering could resolve inside the approved scope were resolved on this branch (see
[CHANGELOG.md](../../CHANGELOG.md)): approval semantics, coverage-based verification, no sample data in local
mode, scanner-role templates, CI, audit checkpoints, preview data leakage, request size limits, honest copy.

### P2 — important improvements

K-12 stable finding IDs · K-13 surface Phase 7 endpoints in the UI · K-14 code splitting · K-15 sample receipt
field · K-16 macOS/Linux packages and Docker image · K-17 real-model integration tests · K-18 real multi-account AWS
run · K-23/K-24 model wiring (with Stage 2) · K-25 an `ollama_available` field that reports Ollama itself ·
automated dependency, secret and SBOM scanning (RR-05) · vault key in the OS keychain (RR-01) · split
`api_server.py` into modules.

### P3 — optional

K-19 per-session preview state · K-20 Presidio by default · K-21 archive historical docs separately ·
K-26 503 for unavailable dependencies · K-27 lifecycle on overview findings · K-28 clean up old repository clones ·
accessibility audit (WCAG 2.1 AA) · third-party timestamping for audit checkpoints.

## What was verified versus assumed

- **Verified by running:** everything in the Evidence table.
- **Verified by reading code:** the security controls listed in the security review; data handling statements in
  `/api/health`.
- **Not verified:** behaviour against a real AWS Organization; T1/T2 with real models; the
  installer on a clean machine; the hosted preview after these changes (it was not redeployed).
