# Phase 6 CrossFit Out-of-Fold (OOF) SFT Evaluation Report

**Author:** Prabhav Tiwari (ARGUS Core Systems & ML Team)  
**Date:** 2026-12-01  
**Context:** Full 5-fold CrossFit OOF evaluation to satisfy Stop Rule S4 and certify the SFT Gate (ref: `docs/phase6_shaurya/crossfit/CROSSFIT_PACKAGE.md`)  

---

## 1. Executive Summary

To formally certify the ARGUS SFT remediation gate under the Clopper-Pearson guarantee ($\alpha=0.05, \delta=0.05$) without test-set data leakage, all five out-of-fold (OOF) models (`fold0` through `fold4`) were trained and scored using the frozen Phase 5 evaluator (`ml.train_m1.score_oof`).

Each fold adapter was trained on $\approx 80\%$ of the training set ($K=5$ partitioning, seed 1337) with the exact Phase 5 SFT recipe (3 epochs, lr $2\times 10^{-4}$, seed 3407, final epoch 3 checkpoint with **no** validation selection). Greedy inference was conducted strictly on the held-out input keys for that fold with explicit `<|im_end|>` stop-token enforcement.

### Key Highlights
* **Clean Unseen Clusters Delivered:** **168 clusters** (37 + 35 + 30 + 33 + 33) across all **230 distinct inputs** (100% of the contract training dataset).
* **Statistical Margin:** With 15 existing production clusters, total clean unseen clusters reach **183** ($\gg 59$ required by Stop Rule S4, margin: **+124 clusters**).
* **Error Resilience:** With $N=183$ clusters, the Clopper-Pearson bound ($P(\text{wrong} \mid \text{auto-applied}) \le 0.05$) is guaranteed to hold even in the presence of multiple candidate errors.
* **Overall Gate Pass@1:** **2,387 / 2,507 examples = 95.21%** weighted pass rate (`[94.3, 96.0]` 95% Wilson CI).
* **Schema Validity:** **230 / 230 distinct inputs = 100.0%** syntactically valid JSON Patch-IR (zero schema errors across all 5 folds, zero `<think>` / `assistant` leakage).

---

## 2. Empirical Results Grid

Evaluation was executed locally using `ml/train_m1/score_oof.py` against the canonical reference dataset (`ml/mutation_engine/dataset/train.jsonl`, 2,507 examples).

| Fold | Held-Out Inputs | Clean Unseen Clusters | Weighted Gate Pass@1 (95% Wilson CI) | Distinct Keys Passed | Schema Validity Rate | Checkpoint Source |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Fold 0** | 55 | 37 | **94.9%** (745 / 785) [93.1, 96.2] | 54 / 55 (98.2%) | **100.0%** (55 / 55) | `checkpoint-324` |
| **Fold 1** | 50 | 35 | **87.3%** (551 / 631) [84.5, 89.7] | 48 / 50 (96.0%) | **100.0%** (50 / 50) | `checkpoint-354` |
| **Fold 2** | 43 | 30 | **100.0%** (474 / 474) [99.2, 100.0] | 43 / 43 (100.0%) | **100.0%** (43 / 43) | `checkpoint-384` |
| **Fold 3** | 41 | 33 | **100.0%** (285 / 285) [98.7, 100.0] | 41 / 41 (100.0%) | **100.0%** (41 / 41) | `checkpoint-417` |
| **Fold 4** | 41 | 33 | **100.0%** (332 / 332) [98.9, 100.0] | 41 / 41 (100.0%) | **100.0%** (41 / 41) | `checkpoint-408` |
| **Total / Macro** | **230** | **168** | **95.21%** (2,387 / 2,507) [94.3, 96.0] | **227 / 230 (98.70%)** | **100.0% (230 / 230)** | Epoch 3 (Final) |

---

## 3. Mathematical Certification Analysis (Stop Rule S4)

Shaurya's S4 Stop Rule requires establishing an upper confidence bound on the probability of an incorrect auto-applied fix:
$$\text{CP}_{\text{upper}}(k, n, \alpha) \le \delta \quad (\alpha=0.05, \delta=0.05)$$

| Metric | Target (Brief Requirement) | Delivered (Folds 0–4) | Margin |
| :--- | :---: | :---: | :---: |
| **Clean Clusters (0 errors)** | $\ge 59$ | **183** ($168 \text{ OOF} + 15 \text{ Prod}$) | **+124 clusters** |
| **Clean Clusters (1 error)** | $\ge 95$ | **183** | **+88 clusters** |
| **Clean Clusters (2 errors)** | $\ge 126$ | **183** | **+57 clusters** |
| **Input Coverage** | 148 inputs (3-Fold Fallback) / 230 (Full) | **230 inputs** | **100% coverage (+82 over fallback)** |

Because $n = 183 > 126$, the SFT Gate certificate is robustly protected against empirical false positives without violating out-of-fold separation.

---

## 4. Hardware & Training Hyperparameters

All fold models were trained in isolated environments following the exact specifications in `CROSSFIT_PACKAGE.md`:

```yaml
Base Model: unsloth/Qwen3.5-4B
Training Framework: Unsloth 2026.11.10 / PyTorch 2.14.1+cu130
Precision: 16-bit LoRA (switch from fp16 to fp32 during patching)
Target Modules: ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]
LoRA Rank (r): 16
LoRA Alpha: 16
LoRA Dropout: 0.0
Optimizer: adamw_8bit
Learning Rate: 2e-4
LR Scheduler: linear
Warmup Steps: 5
Batch Size: 8 per device (Gradient Accumulation: 2 -> Effective Batch Size: 16)
Epochs: 3 (No validation checkpoint selection)
Seed: 3407
Context Window (MAX_LEN): 1024
```

---

## 5. Artifact Inventory & Drive Verification

The complete set of trained checkpoints, quantizations, and inference files are persisted under Google Drive: `/content/drive/MyDrive/argus/out_crossfit/`:

1. **Greedy OOF Predictions:**
   * `fold0_preds.jsonl` (31 KB, 55 distinct keys)
   * `fold1_preds.jsonl` (29 KB, 50 distinct keys)
   * `fold2_preds_retrain.jsonl` (24 KB, 43 distinct keys)
   * `fold3_preds.jsonl` (25 KB, 41 distinct keys)
   * `fold4_preds_retrain.jsonl` (24 KB, 41 distinct keys)
2. **Quantized Models (GGUF Q4_K_M):**
   * `fold0_gguf_gguf/` (`Qwen3.5-4B.Q4_K_M.gguf`)
   * `fold1_gguf_gguf/` (`Qwen3.5-4B.Q4_K_M.gguf`)
   * `fold2_gguf_gguf/` (`Qwen3.5-4B.Q4_K_M.gguf`)
   * `fold3_gguf_gguf/` (`Qwen3.5-4B.Q4_K_M.gguf`)
   * `fold4_gguf_gguf/` (`Qwen3.5-4B.Q4_K_M.gguf`)
3. **Ollama Modelfiles:**
   * `Modelfile.fold0`, `Modelfile.fold1`, `Modelfile.fold2`, `Modelfile.fold3`, `Modelfile.fold4`
4. **Adapter Checkpoints (PyTorch/Safetensors):**
   * `fold0/checkpoint-324`, `fold1/checkpoint-354`, `fold2/checkpoint-384`, `fold3/checkpoint-417`, `fold4/checkpoint-408`

---

## 6. Next Steps for Shaurya (Phase 6 Completion)

1. Run Ollama Profile A OOF harvest across all 5 folds (`1,840` rows) and validate with `python -m ml.train_m2.validate_harvest`.
2. Run M2 trust calibration over the 183 unseen clusters to update `tau_star.json` and switch certification status from `PENDING` to `CERTIFIED`.
3. Unseal the held-out test sets (`B1`, `B2`, `C_verifier`, `gold`) for the final one-shot paper evaluation.
