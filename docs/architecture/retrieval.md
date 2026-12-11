# Retrieval

```
query -> clean up and expand acronyms -> permission filter
      -> vector search + keyword search -> weighted fusion -> de-duplicate
      -> (rerank) -> enough evidence? -> pick sources S1..Sn
```

Code: `backend/app/ai/`.

## Security

Both searches apply `permissions.retrieval_filter` inside the SQL, and rows are loaded through
the same filter again. Facets and snippets come only from documents that passed it. Search
filters can only narrow results. Expired documents and documents not yet in force are excluded;
`as_of` asks about another date.

## Settings

| Setting | Meaning |
|---|---|
| `EAP_RERANKER=http` | Turn on the cross-encoder. First use downloads about 2.3 GB. |
| `EAP_SIMILARITY_THRESHOLD` | Evidence cut-off without a reranker |
| `EAP_RERANK_THRESHOLD` | Evidence cut-off with a reranker (not calibrated yet) |
| Tenant setting `glossary` | `{"terms": {"PTO": "paid time off"}}` |

## Waiting for a language model (Phase 5)

Rewriting follow-up questions, intent classification, multi-query, HyDE and compression.
Spelling correction, parent-child chunks, version-conflict tags and workspace search are not
built.
