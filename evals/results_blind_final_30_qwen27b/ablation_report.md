# AuditProof — 4-Stage Ablation Report

## Summary Table

| Stage | Questions (Ans / Unans) | Accuracy % | Hallucination % | True Abstention % | False Abstention % | Recall@5 % | p50 (ms) | p95 (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `S4_FullAuditProof` | 30 (20/10) | 40.00% | 0.00% | 100.00% | 55.00% | 90.00% | 47073 | 86896 |

*Targets (`docs/EVAL_PLAN.md`): Accuracy ≥ 90%, Hallucination < 2%, True Abstention ≥ 95%, False Abstention < 5%.*

## Failure Mode Breakdown

| Stage | `table_parse` | `retrieval_miss` | `math_error` | `reasoning_error` | `false_abstention` |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `S4_FullAuditProof` | 0 | 0 | 0 | 1 | 11 |
