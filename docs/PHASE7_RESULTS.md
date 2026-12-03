# Phase 7 results: verification gate, tiered pipeline and auto-apply decision

Branch `phase7/backend-assembly`. Spec: Master Guide, "Phase 7: Verification Gate, Tiered Pipeline (T0→T3) &
Auto-Apply Decision — Full Backend Assembly", and `docs/PHASE7_HANDOFF.md` (the M2 runtime contract).

## The deliverable

One function, `remediate.pipeline.remediate_finding(raw_finding, hooks)`, takes a single finding end to end:

```
finding ─▶ airlock (fail closed) ─▶ T0 template ─▶ T1 local model ─▶ [T2 remote, opt-in] ─▶ T3 person
             │                         every candidate: rehydrate (vault) ─▶ compile (+ inverse)
             │                                         ─▶ gate (a) policy (b) graph risk (c) intent (d) principal
             ▼                         first gate-passing fix in sample order ─▶ M2 confidence ─▶ decide()
        privacy receipt                ─▶ auto-apply (plan + rollback exported, audited)  or  approval queue / T3
        + TrustRecord + audit entry    (every finding, every tier, every outcome)
```

`local_engine/pipeline_orchestrator.py` calls it once per finding in every scan: Terraform, Terraform plan and
live AWS. The backend calls it again for `POST /api/findings/{id}/remediate`.

| Piece | Code |
|---|---|
| Single-finding pipeline, hooks | `remediate/pipeline/__init__.py` |
| Patch-IR compiler + inverse | `remediate/compiler/__init__.py`, documented in `remediate/patch_ir/README.md` |
| Four-part verification gate | `verify/gate.py`, documented in `verify/README.md` |
| T1 sampling under the harvest contract (profile A) | `remediate/pipeline/t1.py` |
| T2 remote tier (feature flag, default off) | `remediate/remote_opt/__init__.py` |
| M2 at run time: load, artifact checks, `decide()`, TrustRecord | `remediate/pipeline/trust.py` |
| Drift breaker | `remediate/pipeline/breaker.py` |
| Auto-apply delivery (plan + rollback files) | `remediate/pipeline/applier.py` |
| Hash-chained audit log, approval queue | `local_engine/state_store.py` (`audit_log`, `approval_queue` tables) |
| Endpoints | `backend/api_server.py` |
| Console: p̂, threshold used, action, top contributors, uncertified banner | `dashboard/src/components/approvals/TrustDecisionPanel.tsx` |
| Postman collection | `docs/postman/ARGUS_API.postman_collection.json` |
| CloudGoat replay testbed | `testbeds/cloudgoat/replay_iam_privesc_by_rollback.json` |

## Master Guide steps

| # | Step | Status | Evidence |
|---|---|---|---|
| 1 | Team signature sync | Done as a contract test | `test_upstream_signatures_phase7_depends_on_are_unchanged` pins the signatures of every frozen function Phase 7 calls: airlock, rehydrate, templates, local model, Phase 5 gate, `compute_features`, `decide`, harvest client, PageRank, `apply_delta`. A drift fails CI before it reaches the pipeline. |
| 2 | Patch-IR compiler + inverse | Done | `tests/test_phase7_compiler.py`. Round-trip `apply(apply(before, p), invert(p)) == before`; SG authorize-before-revoke; access ops never compile; RDS disruptive; placeholders listed in `requires_input`. |
| 3 | Tiered pipeline in order (airlock → T0 → T1 → T2 → rehydrate) | Done | `tests/test_phase7_pipeline.py`; the airlock fail-closed tests in `tests/test_pipeline_functional.py` still pass unchanged. |
| 4 | Gate: (a) both Rego libraries, post-patch state; (b) `score_graph` re-run, risk up nowhere and down for the target; (c) intent; (d) no new principal | Done | `tests/test_phase7_gate.py` on the CloudGoat replay graph, with real OPA for (a) and (c). For the normalisation in (b), see below. |
| 5 | T2 feature flag, default off, unit test asserting no network call | Done | `test_t2_off_makes_no_network_call`, `test_full_pipeline_makes_no_network_call_with_t2_off`: socket and urlopen are patched to fail. When T2 is on, the receipt gets `leaked_to_network: true` and a warning is shown. |
| 6 | M2 with identical features + Bayes/conformal decision | Done | `ml/train_m2/features/compute.compute_features` on the profile-A cohort; frozen `decide()`; `threshold_used = max(τ*, 1 − c_esc/c_FA)`. Tested with a toy certified model in the real artifact format (`tests/test_phase7_trust.py`). |
| 7 | Routing: auto-apply (audit, mark applied, keep rollback) or T3 queue (plain diff, risk delta, receipt) | Done | `test_certified_confident_verified_t1_fix_is_auto_applied_with_rollback`; `/api/approval-queue` items carry `plain_diff`, `risk_delta`, `privacy_receipt`. |
| 8 | Receipt for every finding | Done | `test_every_finding_is_routed_never_dropped`: one receipt and one TrustRecord per finding on all three testbeds. |
| 9 | Endpoints + Postman | Done | `tests/test_phase7_api.py`. The collection was replayed against a live agent: 13/13 requests pass. |
| 10 | pytest integration on CloudGoat findings: auto-applied, queued or escalated, never dropped | Done on the replay | Parametrised over `sample_dpdp_infra`, `sample_tfplan` and `cloudgoat_replay`. **The live CloudGoat run is pending** (see Gaps). |
| 11 | Commit | Done | Commits on `phase7/backend-assembly`, not pushed. |

## `docs/PHASE7_HANDOFF.md` checklist

| Item | How it is met |
|---|---|
| Dependency check | `TrustEngine.load()` imports the M2 libraries lazily. Any failure (no joblib/pandas/sklearn, no model) is reported in `/api/trust/status` → `problems`, and autonomy stays OFF. |
| Artifact SHA check (`m2.joblib`, `splits.json`) | `m2.joblib` is compared with `m2.joblib.sha256`, and its sha256 is recorded in every TrustRecord. `splits.json` must match its own hash (`read_splits`); the model and `tau_star.json` must name the same splits hash and the same feature-spec hash as the running registry. Any mismatch leaves autonomy OFF (`test_artifact_checks_refuse_a_tampered_model_or_split`). |
| Config load | `ml/train_m2/configs/decision.json`; the documented defaults apply if it is missing, and that is reported. |
| Gate before M2; escalate-only bypasses M2 | `decide()` is only reached after the gate. A rejection becomes `reject`; an escalate-only patch becomes `human_review` with "M2 is not consulted". |
| `decide()` with the 35 features and `spec_hash` | The feature vector comes from `compute_features` (35 names + `spec_hash` `0c099708cff3be6d…`). |
| TrustRecord audit | Built and validated with the frozen `api_schemas.TrustRecord`; written to the hash-chained audit log for every finding. |
| Console shows `p_hat`, `threshold_used`, action, `top_contributors` | Finding objects and queue items carry them; the Approvals page shows them in `TrustDecisionPanel`. |
| Uncertified → "Autonomous Apply: Disabled (Awaiting Certification)" | Returned by `/api/trust/status` and `/api/approval-queue`, and shown on the Approvals page whenever autonomy is OFF. |
| Never override `tau = null` | `test_uncertified_tau_null_is_never_replaced`: an uncertified τ* gives `threshold_used: null`, `human_review`, and p̂ is still shown. |
| Respect the drift breaker | `default_breaker()` state goes into every `decide()`. Anything but CLOSED means human review. `POST /api/trust/breaker/outcome` and `/reset` let a person report outcomes and re-arm it; both are audited. |
| Generation contract (profile A, `argus-m1-sft`, top_logprobs 5, num_predict 1024) | `remediate/pipeline/t1.py`, asserted in `test_generation_contract_profile_a` and `test_t1_sampler_sends_the_contract_and_parses_rows`. |
| Candidate the pipeline applies = first gate-passing fix in sample order | `test_first_gate_passing_draft_in_sample_order_is_the_one_applied`. This is the row Phase 6 calibrated on (`ml/train_m2/risk/decisions.py`). |

## What auto-apply means here

ARGUS runs with read-only cloud credentials by design: `privacy/iam_guard.py` refuses write access. An auto-applied
change is therefore delivered as two files in the exports folder:
- `<finding>-<patch_sha>.apply.json`: the compiled Terraform attribute changes and boto3 calls, in order;
- `<finding>-<patch_sha>.rollback.json`: the inverse calls and the inverse Patch-IR.

Both carry the TrustRecord id. The finding is marked `APPLIED`, and the audit log records it. The customer's own
deployment path (CI, Terraform, an operator) runs the plan.

Auto-apply additionally requires every one of these, whatever M2 says:
- a T1 profile-A draft (T0 templates and T2 drafts sit outside M2's calibration contract);
- a compilable, non-disruptive change with no open operator inputs;
- graph risk check (b) actually ran;
- OPA was present;
- the breaker is CLOSED.

## Results on this machine

- With the real repository state (`m2.joblib` and `tau_star.json` absent), every finding on every testbed is queued
  or escalated, never auto-applied. The banner is shown. The sample Terraform testbed gives 12 findings: 7 queued
  (verified T0 fixes) and 5 escalated (no template, Ollama not running).
- With a toy certified M2 (logistic, real artifact format, τ* = 0.90), a confident verified T1 versioning fix gets
  p̂ = 0.99 ≥ max(0.90, 0.95). It is auto-applied, and the plan targets the real bucket name, rehydrated from the
  vault. The same fix goes to a person when the breaker is OPEN, when τ* is uncertified, or when the draft is outside
  the training range (OOD).
- `opa test policy/`: 39/39. `tools/check_frozen.py`: all 12 frozen entries equal tag `b5d4467`.
- Full pytest suite: see "Test totals" below.

## Two behaviours worth knowing

1. **Check (b) uses exposure per unit of attacker start, not raw PageRank.** The frozen `score_digraph` is normalised.
   On the CloudGoat replay, restricting the open SSH group cut that group's score by about 90%, and every other node
   rose about 7% only because of renormalisation. A literal "no score went up" test would reject every network fix.
   Dividing by the entry nodes' mass (which equals the restart mass, since entries have no inbound edges) removes the
   artefact exactly: unaffected nodes come out equal. Details in `verify/README.md`.
2. **Bare 12-digit account ids now count as identifiers for check (d)**, so a patch that names another account is
   refused.

## Gaps, stated plainly

- **Live CloudGoat run: pending.** The team's AWS account hosts the submitted hackathon deployment and must not be
  changed, so nothing was deployed or scanned live. The integration tests use an offline replay of
  `iam_privesc_by_rollback`. It reproduces the verified ground-truth path (Raynor → his policy →
  `iam:SetDefaultPolicyVersion` → ADMIN_EQUIV, statement Sid `IAMPrivilegeEscalationByRollback`). Its findings come
  from the scanner's own Rego evaluation of the replayed resources. Running `scan_aws_account` against a real
  CloudGoat deployment is the remaining step.
- **M2 is not certified, and its artifact is not shipped.** Autonomy is OFF in every real run, and the auto-apply
  path is only exercised with the toy model. This is the intended fail-closed state until Phase 6 certifies τ*.
- **Endpoints live on the existing stdlib HTTP server, not FastAPI.** The routes are `/api`-prefixed
  (`/api/findings`, `/api/approval-queue`, `/api/audit-log`, `POST /api/findings/{id}/remediate`), behind the
  existing session token and Host checks. Adding a second web framework to the packaged desktop app was not worth the
  risk; the response shapes are the dashboard's finding objects.
- **Re-remediating one finding needs the scan from this session.** Raw scanner records and the attack graph stay in
  memory and are not persisted. After a restart, `POST /api/findings/{id}/remediate` answers 409 "run the scan again".
- **No Rego rule covers IAM privilege escalation itself.** In the CloudGoat replay, the Raynor path is an attack-graph
  edge that the MILP plan and check (b) use, not a policy finding. The IAM remediation for it is
  `remove_policy_statement`, which the gate never passes automatically, so it always reaches a person.

## Test totals

Full repository suite (`pytest -q`, Python 3.14 venv, OPA 1.4.2 from the pinned build cache):
**970 passed, 89 skipped, 3 failed.** The 66 new Phase 7 tests all pass:

| File | Tests |
|---|---|
| compiler | 14 |
| gate | 11 |
| trust / T2 / contract | 21 |
| pipeline | 11 |
| API | 9 |

The three failures do not involve Phase 7 code; Phase 7 changes nothing under `ml/` or `prioritize/`:

- `prioritize/tests/test_hygiene.py::test_allowed_paths_only_changed`: a Phase 3 branch-hygiene test. It asserts that
  `git diff main` touches only `prioritize/` and the Phase 3 docs, so it fails on any branch carrying other work,
  including the pre-Phase-7 baseline commit.
- `ml/train_m2/tests/test_crossfit.py::test_fold_key_files_disjoint_and_union_230`: the fold key files on this Windows
  checkout have CRLF line endings.
- `ml/train_m2/tests/test_licence_audit.py::test_audit_packages_and_render_markdown`: it counts installed packages,
  and this venv has 48 permissive packages where the test expects more than 200.

Other checks:
- `opa test policy/`: 39/39.
- `tools/check_frozen.py`: all 12 frozen entries equal tag `b5d4467`.
- Dashboard `tsc --noEmit`: clean. `vite build`: succeeds.
- Postman collection replayed against a live local agent: 13/13 requests pass.
