# Retrieval evaluation

500 documents, 1000 questions (generated; all splits below, held-out test split at the end).

| Configuration | Recall@5 | MRR | nDCG@10 | Unauthorized | Superseded hits | p95 ms |
|---|---|---|---|---|---|---|
| vector only | 1.0 | 0.991 | 0.993 | 0 | 0 | 325.9 |
| keyword only | 0.926 | 0.895 | 0.911 | 0 | 0 | 94.6 |
| hybrid, RRF | 0.987 | 0.953 | 0.964 | 0 | 0 | 110.1 |
| hybrid, weighted 0.6 | 0.999 | 0.979 | 0.984 | 0 | 0 | 145.4 |
| hybrid, weighted 0.8 (default) | 1.0 | 0.985 | 0.989 | 0 | 0 | 109.2 |
| hybrid + rerank top 10 | 1.0 | 0.996 | 0.997 | 0 | 0 | 1604.5 |
| hybrid + rerank top 30 | 1.0 | 0.996 | 0.997 | 0 | 0 | 3983.1 |

## Recall@5 by category

| Category | vector only | keyword only | hybrid, RRF | hybrid, weighted 0.6 | hybrid, weighted 0.8 (default) | hybrid + rerank top 10 | hybrid + rerank top 30 |
|---|---|---|---|---|---|---|---|
| factual | 1.0 | 0.984 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| keyword | 1.0 | 0.923 | 0.98 | 0.996 | 1.0 | 1.0 | 1.0 |
| paraphrase | 1.0 | 0.858 | 0.974 | 1.0 | 1.0 | 1.0 | 1.0 |
| permission_allowed | 1.0 | 0.894 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| temporal | 1.0 | 0.965 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |

## Knowing when there is no answer

- vector only: abstains correctly 0.131, answers when it should 1; best similarity threshold 0.6203 (F1 0.992).
- keyword only: abstains correctly 1, answers when it should 0; best similarity threshold 0 (F1 0.954).
- hybrid, RRF: abstains correctly 0.131, answers when it should 1; best similarity threshold 0.6203 (F1 0.992).
- hybrid, weighted 0.6: abstains correctly 0.131, answers when it should 1; best similarity threshold 0.6203 (F1 0.992).
- hybrid, weighted 0.8 (default): abstains correctly 0.131, answers when it should 1; best similarity threshold 0.6203 (F1 0.992).
- hybrid + rerank top 10: abstains correctly 0.774, answers when it should 0.999; best top_score threshold 0.1053 (F1 0.994).
- hybrid + rerank top 30: abstains correctly 0.774, answers when it should 0.999; best top_score threshold 0.1053 (F1 0.994).

## Misses of the default configuration


## Held-out test split (thresholds chosen on val)

| Configuration | Recall@5 | Precision@5 | MRR | nDCG@10 | Abstain precision | Abstain recall |
|---|---|---|---|---|---|---|
| vector only | 1.0 | 0.2 | 0.993 | 0.995 | 0.923 | 0.857 |
| keyword only | 0.927 | 0.185 | 0.887 | 0.906 | 0.0 | 0.0 |
| hybrid, RRF | 1.0 | 0.2 | 0.95 | 0.963 | 0.923 | 0.857 |
| hybrid, weighted 0.6 | 0.995 | 0.199 | 0.983 | 0.987 | 0.923 | 0.857 |
| hybrid, weighted 0.8 (default) | 1.0 | 0.2 | 0.99 | 0.993 | 0.923 | 0.857 |
| hybrid + rerank top 10 | 1.0 | 0.2 | 0.994 | 0.995 | 1.0 | 0.929 |
| hybrid + rerank top 30 | 1.0 | 0.2 | 0.994 | 0.995 | 1.0 | 0.929 |

Recall@5 on test by category (default): factual 1.0, keyword 1.0, paraphrase 1.0, permission_allowed 1.0, temporal 1.0
