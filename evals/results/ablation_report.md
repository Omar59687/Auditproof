# AuditProof — 4-Stage Ablation Report

## Summary Table

| Stage | Questions (Ans / Unans) | Accuracy % | Hallucination % | True Abstention % | False Abstention % | Recall@5 % | p50 (ms) | p95 (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `S1_NaiveRAG` | 12 (8/4) | 25.00% | 71.43% | 75.00% | 25.00% | 50.00% | 3159 | 28463 |
| `S2_TablesAndTree` | 12 (8/4) | 62.50% | 44.44% | 75.00% | 0.00% | 100.00% | 8734 | 27804 |
| `S3_MathSandbox` | 12 (8/4) | 62.50% | 28.57% | 100.00% | 12.50% | 100.00% | 15368 | 39582 |
| `S4_FullAuditProof` | 12 (8/4) | 87.50% | 0.00% | 100.00% | 12.50% | 100.00% | 31280 | 59366 |

*Targets (`docs/EVAL_PLAN.md`): Accuracy ≥ 90%, Hallucination < 2%, True Abstention ≥ 95%, False Abstention < 5%.*

## Failure Mode Breakdown

| Stage | `table_parse` | `retrieval_miss` | `math_error` | `reasoning_error` | `false_abstention` |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `S1_NaiveRAG` | 0 | 2 | 1 | 2 | 2 |
| `S2_TablesAndTree` | 0 | 0 | 1 | 3 | 0 |
| `S3_MathSandbox` | 0 | 0 | 1 | 1 | 1 |
| `S4_FullAuditProof` | 0 | 0 | 0 | 0 | 1 |

## Headline Delta

- **Accuracy (`S4_FullAuditProof` vs `S1_NaiveRAG`):** +62.50 pp
- **Hallucination Rate (`S4_FullAuditProof` vs `S1_NaiveRAG`):** -71.43 pp
- **True Abstention Rate (`S4_FullAuditProof` vs `S1_NaiveRAG`):** +25.00 pp
- **Retrieval Recall@5 (`S4_FullAuditProof` vs `S1_NaiveRAG`):** +50.00 pp
