# Phase 6 Results Summary

## 1. Held-Out Evaluation Status

### Held-Out Evaluation Results

```json
{
  "sft_gate_only::heldout_unseen92": {
    "auto_apply_rate": 0.0,
    "b4_verdict": "uninformative",
    "b5_blocker": "B4=uninformative (n_accepted=0, ucb_strict=1.0000)",
    "b5_verdict": "FAIL",
    "harmful_errors": 0,
    "in_sample": false,
    "n_accepted": 0,
    "n_decisions": 0,
    "n_target_clusters": 76,
    "realized_error_rate": null,
    "realized_harmful_error_rate": null,
    "strict_errors": 0,
    "ucb_harmful": 1.0,
    "ucb_strict": 1.0
  },
  "sft_gate_only::heldout_all132": {
    "auto_apply_rate": 1.0,
    "b4_verdict": "uninformative",
    "b5_blocker": "B4=uninformative (n_accepted=46, ucb_strict=0.0630)",
    "b5_verdict": "FAIL",
    "harmful_errors": 0,
    "in_sample": true,
    "in_sample_note": "includes seen clusters (in-sample; error rate understated)",
    "n_accepted": 46,
    "n_decisions": 46,
    "n_target_clusters": 132,
    "realized_error_rate": 0.0,
    "realized_harmful_error_rate": 0.0,
    "strict_errors": 0,
    "ucb_harmful": 0.06304930167405448,
    "ucb_strict": 0.06304930167405448
  },
  "rft_v2_m2_per_generator::heldout_unseen92": {
    "autonomy": "OFF (no certified threshold)",
    "b2_verdict": "NOT RUN",
    "b3_verdict": "NOT RUN",
    "status": "NOT RUN: artifact absent"
  },
  "pooled_p6a_baseline::heldout_unseen92": {
    "auroc": NaN,
    "autonomy": "OFF (no certified threshold)",
    "base_error_rate": null,
    "brier": NaN,
    "detail": "0 reference-labeled unseen decisions",
    "ece": NaN,
    "n_clusters": 0,
    "n_decisions": 0,
    "note": "confounded baseline, no claim",
    "tau": null
  }
}
```

## 2. Baseline Test Verification

| Test Suite | Result |
|---|---|
| ml/tests | 124 passed |
| ml/train_m2/tests | 244 passed |

## 3. Cross-Fit Folds Package (P6f-1)

- Seed: 1337
- K: 5
- Total train inputs: 230

| Fold | Total Inputs | Heldout Overlap | In A_val |
|---|---|---|---|
| 0 | 55 | 17 | 16 |
| 1 | 50 | 15 | 13 |
| 2 | 43 | 12 | 11 |
| 3 | 41 | 6 | 7 |
| 4 | 41 | 6 | 8 |

## 4. Calibration & LTT Guarantee Status (tau_star.json)

### Certification Status: NOT CERTIFIED; auto-apply OFF

- Certification: NOT CERTIFIED; auto-apply OFF
- Stop Rule S4: not closed (failed pre-registered criteria C4 [n_acc=98, k_acc=14, cp_upper=0.2143 > 0.05, cp_min_n=434], C5 [n_acc=75, k_acc=14, cp_upper=0.2763 > 0.05, cp_min_n=434], C6 [single-class val on {0,1,3} and A_val in train/val/cal])
- OOF findings: 168 clean clusters (165 decision clusters, 32 decision-level negatives; 31 wrong greedy: fold 2 18/30, fold 4 12/33, folds {0,1,3} 1/105); fold-ID macro OVR AUC 0.7924; 87 non-test decision-level natural negatives across all generators (rft_v2 50, sft_oof 32, zeroshot 4, rft 1, sft 0) plus 144 corruptor negatives (< 300)

- Certified: False
- Alpha: 0.05
- Delta: 0.05
- Calibration clusters available (n_total): 50
- Minimum clusters required (n_min): 59
- Tau threshold: None
- Message: only 50 calibration clusters; need >= 59 for alpha=0.05, delta=0.05: autonomy stays OFF (no certified threshold)

## 5. Monte Carlo Guarantee Simulation (mc_guarantee.json)

Regimes evaluated: 4  |  Reps per regime: 2000

| Regime | n_cal | true_err | certified_frac | LTT_coverage | CRC_coverage | CRC_exceeds_alpha | max_cond_error |
|---|---|---|---|---|---|---|---|
| exchangeable_low_error | 80 | 0.02 | 0.9715 | 1.0 | 1.0 | False | 0.02 |
| exchangeable_at_alpha | 80 | 0.05 | 0.6295 | 1.0 | 0.9965 | False | 0.0503 |
| label_shift_adversarial | 80 | 0.02 | 0.3755 | 1.0 | 1.0 | False | 0.0212 |
| covariate_shift_small_n | 30 | 0.08 | 0.0 | None | 0.9035 | True | 0.0754 |

## 6. Feature Parity Check (parity_500.json)

- Status: **PASS**
- Rows checked: 500
- Mismatches: 0

## 7. Licence Audit (licence_audit.json)

- Total declared packages: 264
  - Permissive: 250
  - Copyleft: 4
  - Unverified / Not Installed: 10
- Base model (unsloth/Qwen3.5-4B): UNVERIFIED (UNVERIFIED)
- C-mined dataset rows: 37 (Copyleft rows: 1)
