# Testing

How ARGUS is tested, how to run each suite, what CI runs, and what is still checked by hand.

## Principles

- **Hermetic by default.** No test needs AWS, Ollama, a GPU or the network. AWS is stubbed with botocore
  `Stubber`; the model tier is stubbed or reported offline; OPA is a local binary.
- **Random ports only.** Servers in tests bind `127.0.0.1:0`. Nothing uses `8742`, where an installed agent may run.
- **No silent skips for the gate.** With `ARGUS_REQUIRE_OPA=1` (set in CI) a missing OPA binary fails the run
  (`tests/conftest.py`) instead of skipping the verification-gate tests.
- **Every fixed defect gets a regression test**, named after the behaviour, not the ticket.
- **Mocked model output is never reported as model quality.** Tests that stub T1/T2 check plumbing (routing,
  schema validation, receipts, "no socket when off"), not drafting accuracy.

## Suites

| Suite | What it covers | Command |
|---|---|---|
| Policy | Rego rules for CIS and DPDP | `opa test policy/ -v` |
| API and pipeline (`tests/`) | Every API route in both modes, access control (token, Host, CORS), scan jobs, coverage, re-scan verification, approvals, patch export, pull requests, AWS CLI fixes, scanner-role templates, audit chain, Phase 7 compiler / gate / trust | `pytest tests -q` |
| README walkthrough | Scan the sample, approve, export, `git apply`, re-scan → verified, audit chain intact | `pytest tests/test_readme_walkthrough.py -q` |
| Risk | Attack-graph loading, Personalized PageRank | `pytest risk/tests -q` |
| Privacy | Airlock, vault, scrubbers, IAM guard | `pytest privacy/tests -q` |
| Planner | Interdiction MILP, baselines, evaluation helpers | `pytest prioritize/tests -q` |
| Contracts | Frozen ML contract documentation | `pytest ml/tests/test_contracts_doc.py -q` |
| Scanner role | CloudFormation lint and policy-as-code | `cfn-lint deploy/aws/*.yaml`; `cfn-guard test -r deploy/aws/rules/argus-scanner-role.guard -t deploy/aws/rules/argus-scanner-role.tests.yaml` |
| Dashboard | Type safety and production build | `cd dashboard && npm run typecheck && npx vite build` |
| Browser E2E (`tests/e2e`) | Local start shows no sample data on any page; agent disconnect shows an error, not sample data; switching from the hosted preview to the agent drops sample data; approving keeps a finding open | `ARGUS_E2E=1 pytest tests/e2e -q` |

### Environment variables for tests

| Variable | Effect |
|---|---|
| `OPA_BIN` | Path to the `opa` binary when it is not on `PATH` |
| `ARGUS_REQUIRE_OPA=1` | Fail if OPA is missing (CI) |
| `ARGUS_E2E=1` | Run the browser tests (needs `pip install playwright`, a browser and `dashboard/dist`) |
| `ARGUS_E2E_CHANNEL` | Use an installed browser, e.g. `msedge` or `chrome`; default is Playwright's Chromium (`python -m playwright install chromium`) |

## Continuous integration

`.github/workflows/tests.yml` runs on pushes to `main` and `release/**` and on pull requests to `main`:

| Job | Steps |
|---|---|
| `python` | Install pinned dependencies (`requirements-ci.txt`); download OPA v1.4.2 and check its SHA-256; `opa test policy/`; `pytest tests`; `pytest risk/tests privacy/tests prioritize/tests ml/tests/test_contracts_doc.py`; build the Word document from the Markdown sources (fails if a source heading moved) |
| `cloudformation` | cfn-lint 1.61.0; cfn-guard 3.4.0 (checksum-verified) rule tests and template validation |
| `dashboard` | Node 20, `npm ci`, typecheck, build |
| `e2e` | After `python` and `dashboard`: build the dashboard, install Playwright 1.65.3 with Chromium, download OPA (checksum-verified), run `tests/e2e` and the desktop packaging smoke test (`test_desktop_main_smoke_test_function`) |

The workflow has `permissions: contents: read` and uses fake AWS credentials so an accidental real call fails fast.
When a test fails, `tools/ci/junit_annotations.py` turns pytest's JUnit report into one annotation per failing test,
so the failures show on the run and the pull request without opening the job log.

The `python` job does not build the dashboard. `tests/conftest.py` gives the API tests a minimal stand-in page when `dashboard/dist` is missing. The packaging smoke test checks the real build, so it skips without `dashboard/dist`; it runs in the `e2e` job, which builds the dashboard.

## Not automated yet (manual or deferred)

| Area | Why | How it is checked today |
|---|---|---|
| T1 with a real local model | Model management awaits Stage 2 approval; CI has no GPU or model | Manual run with Ollama and `argus-m1-sft`; results are not claimed as product metrics |
| T2 with a real endpoint | Opt-in, needs a provider account | Unit tests with a fake transport |
| Live AWS against a real account | Needs a sandbox AWS Organization (paid) | botocore stubs; manual runs on a personal sandbox |
| Windows installer on a clean VM | Needs a VM image | `ARGUS.exe --smoke-test` during `packaging/build_win.ps1` |
| Accessibility audit (WCAG 2.1 AA) | No automated a11y tooling yet | Manual keyboard and contrast checks on changed screens |
| Load and performance | Single-user local tool; preview is low traffic | MILP solve-time benchmark (`prioritize/benchmark_results.json`) |

## Writing a new test

- API behaviour: start `ThreadingHTTPServer(("127.0.0.1", 0), ArgusAppHandler)` the way `tests/test_scan_jobs_api.py`
  does, with `ARGUS_RUNTIME_MODE`, `ARGUS_DATA_DIR` and a fresh `LocalStateStore`. `STATE` is process-wide: in the
  teardown, restore the environment (`monkeypatch.undo()`) **before** `STATE.reset()`, or later modules inherit an
  empty local workspace.
- Send `X-Argus-Token: get_session_token()` on local-agent requests.
- Use files under `testbeds/` or `tmp_path`; never real account IDs or keys.
