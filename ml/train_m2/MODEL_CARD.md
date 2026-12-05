# M2 Model Card: ARGUS Trust Engine & Calibrated Auto-Apply

## 1. Model Details

- **Model Name:** ARGUS Trust Engine (M2)
- **Version:** m2-v1 (Phase 6)
- **Model Type:** Calibrated selective classifier (regularised Logistic Regression with Isotonic Calibrator as baseline; per-generator models for primary evaluation)
- **Primary Objective:** Provide calibrated confidence estimates and risk-controlled auto-apply decisions for machine-generated cloud remediation patches that have already passed the QA gate.
- **Decision Unit:** Cluster level (`input_key`, unique model-input hash). One decision per cluster representing the first gate-passing candidate draft.
- **Seed:** 1337
- **Label Definition:** `strict_minimal_correct_v1` (strict oracle: patch passes gate, leaves decoys untouched, introduces no side effects, is minimal, and matches full semantic intent).
- **Primary Generator Evaluated:** `argus-m1-sft` (SFT, Rule 5.2 deployment model).

## 2. Intended Use

- **Primary Intended Use:** Decide whether a verified, gate-passing Patch-IR remediation candidate may safely auto-apply without human intervention in cloud environments (AWS IAM, S3, RDS, CIS Benchmarks, DPDP rules).
- **Execution Context:** M2 acts strictly after the deterministic Rego QA gate. The gate verifies syntax, schema conformity, and rule silence. M2 subsequently scores the semantic confidence of the candidate patch.
- **Scope Restriction:**
  - Valid ONLY for drafts generated under **Harvest Profile A**:
    - Format: Patch-IR JSON schema (`remediate/patch_ir/schema.json`).
    - Modelfile PARAMETERs: `presence_penalty 1.5`, `top_k 20`, `top_p 0.95`.
    - Sampling: sample 0 greedy, samples 1-7 at `temperature 0.7` with seeds 1-7.
    - Runtime: Ollama 0.40.11 (recorded in committed harvest manifests, e.g. ml/train_m2/harvest_manifests/sft_A.json).
  - Valid ONLY on fix-route candidates. Escalate-route findings and escalate-only patches bypass M2 entirely and route directly to human review.

## 3. What M2 is NOT

- **NOT a Security Guarantee:** M2 is an empirical classifier and risk-control layer. It provides statistical risk bounds under exchangeability assumptions, not formal semantic verification.
- **NOT Valid on Other Generators or Prompts:** M2 confidence calibration is strictly conditioned on Profile A generation. M2 scores are invalid if evaluated on completions from other models, temperatures, prompt templates, or inference engines.
- **NOT Calibrated on Test Sets:** Calibration and threshold selection use non-test clusters exclusively. No held-out test cluster was consulted to choose models, features, calibrators, or thresholds.
- **NOT an Evaluator for Escalate Patches:** Escalate patches bypass M2 by design. Gate-rejected candidates are never scored by M2.

## 4. Training and Calibration Data

- **Harvest Corpus:** 10,272 completions generated from 321 distinct input clusters (`ml/train_m2/contract/harvest_inputs.jsonl`) across 4 generators (`zeroshot`, `sft`, `rft`, `rft_v2`), 8 samples per input.
- **Partitions (`ml/train_m2/out/m2/splits.json`):**
  - Splits SHA256: `6b6b7bf7daa0356593af6f9e207f63016df0c9e580e1fc24092c4364d50ba2bb`
  - Train: 105 clusters (1,770 rows in pooled harvest training)
  - Val: 34 clusters (571 rows in pooled validation; 561 positive, 10 negative)
  - Cal: 50 clusters (includes 15 forced cal clusters from A_val-only inputs)
  - Test: 132 clusters (held-out union of B1, B2, C_verifier, gold; sealed)
- **Features (`ml/train_m2/out/reports/m2_feature_spec.md`):**
  - Spec Hash: `0c099708cff3be6d30e2dadeccd7467d7fd4a452088ec81b4600994310959e50`
  - 35 features spanning 4 active groups:
    - Group U (Uncertainty & Logprobs): token logprob mean, min, p10, std, sequence logprob, op token logprob, value min logprob, entropy mean, margin mean.
    - Group C (Consistency & Sampling): agreement rate, n distinct patches, modal share, greedy is modal, cluster entropy norm, valid-over-requested ratio.
    - Group S (Syntactic & Complexity): op count, counts per op type (set_attr, enable_feature, restrict_cidr, set_lifecycle_rule, add_policy_statement, remove_policy_statement, escalate), rule fields write fraction, patch length, placeholder usage.
    - Group R (Rule & Route Context): rule family indicator, rule code, rule field count, route is escalate.
    - Groups X, G, H of the Master Plan are not implemented.

## 5. Risk Control & Certification (LTT)

- **Framework:** Learn-Then-Test (LTT) fixed-sequence hypothesis testing over a pre-specified threshold grid (`ml/train_m2/risk/ltt.py`, grid SHA256 `3829cdf06e159e6e54869ccfd520324300bac2875a57e0c6b65a546d517b6553`).
- **Nominal Guarantees:** Target error rate alpha = 0.05, failure probability delta = 0.05.
- **Statistical Rule of N:** Minimum calibration sample size required for certification at zero errors is `n_min = 59` clusters (`rule_of_n(0.05, 0.05)`).
- **Current Production Status:**
  - Certified: `false`
  - Threshold `tau`: `null` (autonomy OFF, all gate-passing patches route to human review)
  - Current calibration sample size: `n_total = 50` clusters (50 < 59)
  - Certification Status: **NOT CERTIFIED; auto-apply OFF** (S4 **not closed**; failed pre-registered criteria `C4` [`n_acc=98`, `k_acc=14`, `cp_upper=0.2143 > 0.05`, `cp_min_n=434`], `C5` [`n_acc=75`, `k_acc=14`, `cp_upper=0.2763 > 0.05`, `cp_min_n=434`], `C6` [`folds_013` single-class `val` `val_neg=0` and `A_val` clusters present in `train`/`val`/`cal`])

## 6. Known Limitations & Audit Findings

1. **Inherited Contamination (A1-S Audit Check K6):**
   The Phase 5 training set shared 56 input clusters with the held-out test sets (B1: 36/36, B2: 10/10, C_verifier: 32/108, gold: 14/30). While row hashes differ, cluster keys overlap. Primary held-out evaluation is strictly confined to the 92 unseen held-out clusters (76 C_verifier + 16 gold).
2. **Logprob Semantics (A1-S Audit Check K13):**
   The audit found chosen-token == top-1 on greedy rows at 0.931 (zeroshot) and 0.916 (rft_v2) vs 1.000 for sft/rft; this is consistent with the penalty (or grammar masking) acting after the reported logprobs, which cannot be separated without running Ollama, so it is NOT proven. Token logprob features reflect pre-penalty logits rather than the exact sampled token distribution.
3. **Tiny Clean Unseen Pool & Post-OOF Findings (A1-S Audit Check K12 & Stop Rule S4):**
   Before out-of-fold (OOF) harvesting, only 15 clean unseen clusters existed in non-test data for SFT (`A_val`-only inputs). After delivering the 5-fold `sft_oof` harvest (1,840 rows, Ollama `0.40.19`; folds 2 and 4 retrained by Prabhav with unverified recipe), `sft_oof` yielded 168 clean clusters (165 decision clusters, 32 decision-level negatives; 31 wrong greedy clusters: fold 2 `18/30`, fold 4 `12/33`, folds `{0,1,3}` `1/105`), with strong cross-fold confound (5-class fold-ID macro OVR AUC `0.7924`). Pre-registered criteria `C4`, `C5`, and `C6` failed, so Stop Rule S4 is **not closed** and autonomy remains OFF.
4. **Natural Negative Scarcity (Stop Rule S1 Triggered):**
   Across non-test decision-level clusters, natural negatives total 87 (`rft_v2`: 50, `sft_oof`: 32, `zeroshot`: 4, `rft`: 1, `sft`: 0) vs the 59-natural-cluster bar; corruptor negatives total 144 rows (103 non-test clusters) vs the 300 bar. Primary discrimination evaluation is restricted to generators with non-trivial error rates.
5. **Base Model Licence UNVERIFIED:**
   Base model `unsloth/Qwen3.5-4B` lacks an in-repository licence declaration or commercial grant; its licence status remains UNVERIFIED.

## 7. Performance & Verification Metrics

- **Validation Set (In-Sample Calibration Baseline):**
  - Selected Model: Logistic Regression
  - Selected Calibrator: Isotonic (Val Log-loss: 0.0033, ECE: 0.0)
- **Simulation Verification (Monte-Carlo Guarantee):**
  - LTT coverage across 2,000 repetitions in exchangeable regimes: 1.000 (exceeds 0.94 target).
  - CRC baseline demonstrated failure of conditional error control in covariate shift regime (conditional error 0.0754 > alpha + SE).
- **Feature Parity:**
  - 100% bit-identical match across 500-row replay of harvest features (0 mismatches).
- **Held-Out Evaluation (One-Shot Protocol, `RUN_LOG_M2.md`):**
  - Why unseen held-out has 0 reference-labeled decisions: `C_verifier` unseen (76) and `gold` unseen (16) overlap completely (`overlap = 16`, union = `76` distinct unseen clusters). All 76 unseen clusters lack reference patches (`oracle_class = unknown`, `strict_correct = None`), so `select_decisions` yields `0` reference-oracle decisions (`n_decisions = 0`). Reference-labeled held-out decisions (`n_decisions = 46`) exist only on the 56 seen clusters (`B1`: 26, `B2`: 8, `C_verifier` seen: 31, `gold` seen: 13; union = 46 fix-route decisions, in-sample).
  - `sft_gate_only` on `heldout_unseen92`: `n_target_clusters = 76`, `n_decisions = 0`, `n_accepted = 0`, `ucb_strict = 1.0`, `b4_verdict = uninformative` (`INSUFFICIENT EVIDENCE`), `b5_verdict = FAIL`.
  - `sft_gate_only` on `heldout_all132` (in-sample; 56 seen + 76 unseen): `n_decisions = 46`, `strict_errors = 0`, `harmful_errors = 0`, `ucb_strict = 0.06304930167405448`, `auto_apply_rate = 1.0`, `b4_verdict = uninformative` (`INSUFFICIENT EVIDENCE`, `46 < 59`), `b5_verdict = FAIL`.
  - `rft_v2_m2_per_generator` on `heldout_unseen92`: `NOT RUN: artifact absent` (`59` unseen clusters have a gate-passing fix draft, `0` have reference labels -> `0 < 5` negative clusters -> `B2` and `B3` are `INSUFFICIENT EVIDENCE`; `autonomy = OFF (no certified threshold)`).
  - `pooled_p6a_baseline` on `heldout_unseen92`: `n_decisions = 0` (`0 reference-labeled unseen decisions`, `note = confounded baseline, no claim`, `autonomy = OFF (no certified threshold)`).
  - Bar verdicts (`B1..B8`): `B1 = FAIL` (`231` or `210 < 300`); `B2 = INSUFFICIENT EVIDENCE`; `B3 = INSUFFICIENT EVIDENCE`; `B4 = INSUFFICIENT EVIDENCE` (`uninformative`); `B5 = FAIL`; `B6 = PASS`; `B7 = REPORTED (no pass/fail bar)`; `B8 = PASS`.
  - Caveats: `sft_oof` folds 2 and 4 come from models retrained by Prabhav with an unverified recipe; Ollama was `0.40.19` for `sft_oof` vs `0.40.11` for the other generators; gate-only SFT error rates depend on the inference stack.
  - Certification status: **NOT CERTIFIED; auto-apply OFF** (`tau = null`)
  - Stop Rule S4 resolution: **not closed** (failed `C4`, `C5`, `C6`)
