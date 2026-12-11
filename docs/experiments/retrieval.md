# Retrieval experiments

Numbers come from `make eval`; the full table is in `evaluation/reports/retrieval.md`.
30 documents, 83 questions, real `bge-m3` embeddings. The reranking rows come from a run with
`EAP_EVAL_RERANK=1` (`bge-reranker-v2-m3` on CPU).

| Configuration | Recall@5 | MRR | nDCG@10 | p95 ms |
|---|---|---|---|---|
| Vector only | 1.000 | 0.985 | 0.985 | 634 |
| Keyword only | 0.788 | 0.701 | 0.720 | 104 |
| Hybrid, reciprocal rank fusion | 0.955 | 0.876 | 0.896 | 436 |
| Hybrid, weighted (vector 0.6) | 1.000 | 0.888 | 0.914 | 483 |
| **Hybrid, weighted (vector 0.8), default** | **1.000** | **0.982** | **0.983** | **448** |
| Hybrid + rerank top 10 | 1.000 | 0.975 | 0.980 | 1993 |
| Hybrid + rerank top 30 | 1.000 | 0.975 | 0.980 | 5218 |

## Decisions

- **Weighted fusion at 0.8.** Reciprocal rank fusion lets weak keyword matches displace good
  vector matches. On this corpus hybrid is not better than vector alone; keyword search is
  kept for codes and rare terms, and exact document codes always rank first.
- **Reranker off.** It did not improve ranking here, multiplied p95 latency by 4 to 12 on CPU,
  and with the 0.05 evidence threshold answered only 82% of answerable questions instead of
  95.5%. A corpus where the right passage is often missed would be a reason to measure again,
  with a recalibrated threshold. Turn it on with `RERANKER=http`.

## How much to trust this

- The corpus is small, synthetic and written by one author, so the scores are optimistic and
  there is little room for a reranker to help.
- The default and the evidence threshold (0.53) were chosen on the same questions they are
  scored on. There is no held-out set yet.
- Evidence detection is weak at the margin: it correctly abstains on 94% of unanswerable
  questions, and refuses 4.5% of answerable ones.

## Not run yet

Chunk sizes and chunkers, contextual header on/off, `ef_search` values (meaningless at this
size), multi-query and HyDE, and latency at one million chunks.
