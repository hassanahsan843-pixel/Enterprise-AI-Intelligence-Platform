# Retrieval evaluation

30 documents, 83 questions.

| Configuration | Recall@5 | MRR | nDCG@10 | Unauthorized | Superseded hits | p95 ms |
|---|---|---|---|---|---|---|
| vector only | 1.0 | 0.985 | 0.985 | 0 | 0 | 633.6 |
| keyword only | 0.788 | 0.701 | 0.72 | 0 | 0 | 104.0 |
| hybrid, RRF | 0.955 | 0.876 | 0.896 | 0 | 0 | 436.3 |
| hybrid, weighted 0.6 | 1.0 | 0.888 | 0.914 | 0 | 0 | 482.5 |
| hybrid, weighted 0.8 (default) | 1.0 | 0.982 | 0.983 | 0 | 0 | 448.0 |
| hybrid + rerank top 10 | 1.0 | 0.975 | 0.98 | 0 | 0 | 1993.3 |
| hybrid + rerank top 30 | 1.0 | 0.975 | 0.98 | 0 | 0 | 5218.3 |

## Recall@5 by category

| Category | vector only | keyword only | hybrid, RRF | hybrid, weighted 0.6 | hybrid, weighted 0.8 (default) | hybrid + rerank top 10 | hybrid + rerank top 30 |
|---|---|---|---|---|---|---|---|
| adversarial | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| ambiguous | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| conflicting | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| factual | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| keyword | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| multi_doc | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| multi_hop | 1.0 | 0.8 | 0.8 | 1.0 | 1.0 | 1.0 | 1.0 |
| multilingual | 1.0 | 0.333 | 0.833 | 1.0 | 1.0 | 1.0 | 1.0 |
| security | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| semantic | 1.0 | 0.182 | 0.909 | 1.0 | 1.0 | 1.0 | 1.0 |
| temporal | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |

## Knowing when there is no answer

- vector only: abstains correctly 0.941, answers when it should 0.955; best similarity threshold 0.5363 (F1 0.961).
- keyword only: abstains correctly 1, answers when it should 0.061; best similarity threshold 0 (F1 0.886).
- hybrid, RRF: abstains correctly 0.941, answers when it should 0.955; best similarity threshold 0.5363 (F1 0.961).
- hybrid, weighted 0.6: abstains correctly 0.941, answers when it should 0.955; best similarity threshold 0.5363 (F1 0.961).
- hybrid, weighted 0.8 (default): abstains correctly 0.941, answers when it should 0.955; best similarity threshold 0.5363 (F1 0.961).
- hybrid + rerank top 10: abstains correctly 0.941, answers when it should 0.818; best top_score threshold 0.0007 (F1 0.947).
- hybrid + rerank top 30: abstains correctly 0.941, answers when it should 0.818; best top_score threshold 0.0007 (F1 0.947).

## Misses of the default configuration

