# Harvest validation report

Inputs expected: 321; allow-partial: False; require-manifests: True

## Summary

| generator | profile | lines | coverage | errors | collapse share | verdict |
|---|---|---|---|---|---|---|
| sft_oof | A | 1840 | 100.0% | 0 | 53.4% | PASS |

## sft_oof / profile A

| check | status | detail |
|---|---|---|
| SCHEMA | PASS | all 1840 lines valid |
| FOLDER_FIELDS | PASS | generator and profile match the folder |
| DUPLICATES | PASS | no duplicate (input_key, sample_idx) |
| KEYS | PASS | all input_keys are known |
| COMPLETENESS | PASS | all 1840 (input, sample) pairs present |
| TEXT_EQ_TOKENS | PASS | tokens spell the content on all 1840 successful lines |
| PROFILE | PASS | all lines follow profile A |
| LOGPROB | PASS | no line has mean logprob below -5 |
| ERRORS | PASS | error-line rate 0.00% |
| VERSIONS | PASS | ollama_version ['0.40.19'], 5 fold model(s) |
| MANIFEST | PASS | 5 part(s): sha256 and line counts match |
| REPLICATION | INFO | not applicable (only profile A of zeroshot, sft and rft has Phase 5 logs to compare with) |

## Verdict

ACCEPTED
