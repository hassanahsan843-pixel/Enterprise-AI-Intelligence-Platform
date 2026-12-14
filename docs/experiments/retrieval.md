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
- **Reranker off.** On this small set it did not improve ranking, multiplied p95 latency by 4 to 12 on CPU,
  and with the 0.05 evidence threshold answered only 82% of answerable questions instead of
  95.5%. A corpus where the right passage is often missed would be a reason to measure again,
  with a recalibrated threshold. Turn it on with `RERANKER=http`.

## How much to trust this

- The corpus is small, synthetic and written by one author, so the scores are optimistic and
  there is little room for a reranker to help.
- The default and the evidence threshold (0.53) were chosen on the same questions they are
  scored on. The large set below has a held-out split; it is still generated text.
- Evidence detection is weak at the margin: it correctly abstains on 94% of unanswerable
  questions, and refuses 4.5% of answerable ones.

## Large set (500 documents, 1,000 questions)

`EAP_EVAL_SET=large EAP_EVAL_RERANK=1`, report in `evaluation/reports/retrieval_large.md`.
Generated documents and questions, split into validation and a held-out test split; thresholds
are chosen on validation and scored on test. Run on CPU on 2026-12-13, 2 h 1 min.

| Configuration | Recall@5 | MRR | nDCG@10 | p95 ms |
|---|---|---|---|---|
| Vector only | 1.000 | 0.991 | 0.993 | 326 |
| Keyword only | 0.926 | 0.895 | 0.911 | 95 |
| Hybrid, reciprocal rank fusion | 0.987 | 0.953 | 0.964 | 110 |
| Hybrid, weighted (vector 0.6) | 0.999 | 0.979 | 0.984 | 145 |
| **Hybrid, weighted (vector 0.8), default** | **1.000** | **0.985** | **0.989** | **109** |
| Hybrid + rerank top 10 | 1.000 | 0.996 | 0.997 | 1605 |
| Hybrid + rerank top 30 | 1.000 | 0.996 | 0.997 | 3983 |

Held-out test split, knowing when there is no answer:

| Configuration | Abstain precision | Abstain recall |
|---|---|---|
| Default, similarity threshold | 0.923 | 0.857 |
| Rerank top 10, reranker-score threshold | 1.000 | 0.929 |

What this changes:

- Unauthorized results and superseded-version hits were 0 for every configuration.
- **Reranking helps a little here.** MRR rises from 0.985 to 0.996, and the reranker score is a
  much better "no answer" signal (it abstains correctly on 77% of unanswerable validation
  questions instead of 13% at the best similarity threshold). The cost is 15 times the p95
  latency on CPU (1.6 s against 0.11 s), so it stays off by default; on a GPU, or where wrong
  answers cost more than slow ones, turn it on with `RERANKER=http` and top 10 (top 30 adds
  latency and nothing else).
- The default fusion choice holds on the larger set: weighted 0.8 beats RRF and 0.6.

## Not run yet

Chunk sizes and chunkers, contextual header on/off, `ef_search` values (meaningless at this
size), multi-query and HyDE, and latency at one million chunks.
