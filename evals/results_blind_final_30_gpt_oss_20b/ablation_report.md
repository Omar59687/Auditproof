# AuditProof — 4-Stage Ablation Report

## Summary Table

| Stage | Questions (Ans / Unans) | Accuracy % | Hallucination % | True Abstention % | False Abstention % | Recall@5 % | p50 (ms) | p95 (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `S1_NaiveRAG` | 30 (20/10) | 30.00% | 64.71% | 50.00% | 40.00% | 55.00% | 22985 | 23412 |
| `S4_FullAuditProof` | 30 (20/10) | 60.00% | 0.00% | 100.00% | 30.00% | 90.00% | 46273 | 273592 |

*Targets (`docs/EVAL_PLAN.md`): Accuracy ≥ 90%, Hallucination < 2%, True Abstention ≥ 95%, False Abstention < 5%.*

## Failure Mode Breakdown

| Stage | `table_parse` | `retrieval_miss` | `math_error` | `reasoning_error` | `false_abstention` |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `S1_NaiveRAG` | 0 | 3 | 1 | 7 | 8 |
| `S4_FullAuditProof` | 0 | 0 | 0 | 2 | 6 |

## Headline Delta

- **Accuracy (`S4_FullAuditProof` vs `S1_NaiveRAG`):** +30.00 pp
- **Hallucination Rate (`S4_FullAuditProof` vs `S1_NaiveRAG`):** -64.71 pp
- **True Abstention Rate (`S4_FullAuditProof` vs `S1_NaiveRAG`):** +50.00 pp
- **Retrieval Recall@5 (`S4_FullAuditProof` vs `S1_NaiveRAG`):** +35.00 pp
