# Phase 4 — Retrieval Engine + Evaluation Harness (≈2 weeks)

**Goal:** given a query and a `RequestContext`, return the most relevant **authorized** chunks with full provenance, measured by Recall@K, MRR, nDCG on a golden dataset. Build the evaluation harness in this phase so every later change is measured.

## 4.1 Pipeline

```
query ─► normalize ─► (conversation-aware) rewrite ─► intent ─► [expansion: multi-query / HyDE]*
      ─► ACL + metadata filter (SQL predicate from PermissionService)
      ─► vector search (top 50)  ║  keyword search (top 50)     (run concurrently)
      ─► RRF fusion ─► dedupe ─► cross-encoder rerank (top 50 → scores)
      ─► relevance threshold ─► context selection (token budget, diversity, version/date) ─► RetrievalResult
* optional, enabled per config only if eval shows improvement
```

```python
class RetrievalRequest(BaseModel):
    query: str
    conversation_context: list[Turn] = []
    filters: SearchFilters  # department_ids, document_types, date range, document_ids, workspace
    as_of: date | None      # temporal retrieval
    config: RetrievalConfig # k_vector, k_keyword, rrf_k, rerank_top_n, final_k, threshold, token_budget, strategies

class RetrievalResult(BaseModel):
    rewritten_query: str
    intent: Intent
    candidates: list[ScoredChunk]   # every stage's ranks kept for message_retrievals
    selected: list[ContextChunk]
    sufficient_evidence: bool
    timings_ms: dict[str, float]
```

## 4.2 Components

### T4.1 Query normalization (`ai/query/normalize.py`)
Unicode/whitespace cleanup, lowercase copy for keyword search, spelling correction for keyword branch only (`symspellpy` with tenant vocabulary built from chunk terms), acronym expansion from a tenant glossary table (`PTO → paid time off`), language detection. Never alter IDs like `POL-2026-14` (regex-protected tokens).

### T4.2 Conversation-aware rewrite (`ai/query/rewrite.py`)
- Only when the conversation has prior turns and the query looks referential (pronouns, "what about", short query). Heuristic gate first, LLM call second (cheap model, temperature 0, prompt `query.rewrite@v1`, structured output `{standalone_query, needs_retrieval}`).
- Input: last 3 turns (summarized if long), not full history.
- Example: "What about sick leave?" → "What does the company's HR policy specify about sick leave entitlement, approval and documentation?"

### T4.3 Intent classification (`ai/query/intent.py`)
Intents: `qa`, `summarize`, `compare`, `find_documents`, `analytics`, `report`, `chitchat`, `unsupported`. V1: one structured LLM call combined with rewrite (single round-trip). V2 (Phase 11): fine-tuned small classifier with LLM fallback on low confidence. Intent drives the router in Phase 5/7.

### T4.4 Vector search (`ai/retrieval/vector.py`)
```sql
SET LOCAL hnsw.ef_search = 100;
SET LOCAL hnsw.iterative_scan = relaxed_order;  -- pgvector ≥0.8: keeps recall when filters are selective
SELECT c.id, 1 - (e.embedding <=> :qvec) AS score
FROM chunk_embeddings e
JOIN chunks c ON c.id = e.chunk_id
JOIN documents d ON d.id = c.document_id
WHERE e.embedding_model_id = :model_id
  AND <permission predicate from PermissionService.retrieval_filter(ctx)>
  AND <user filters>
ORDER BY e.embedding <=> :qvec
LIMIT :k;
```
Query embedding cached in Redis by `(model, sha256(query))` for 24h. If filters are extremely selective (e.g. 1 document), planner falls back to exact scan — acceptable and correct.

### T4.5 Keyword search (`ai/retrieval/keyword.py`)
`websearch_to_tsquery(regconfig, :q)` with `ts_rank_cd(tsv, q, 32)`; same permission predicate. Exact-ID boost: if the query contains an identifier pattern, add `OR content ILIKE '%POL-2026-14%'` branch (trigram GIN index `pg_trgm`) with high rank. (Optional V2: BM25 via `pg_search`/ParadeDB extension, compared in eval.)

### T4.6 Fusion (`ai/retrieval/fusion.py`)
```python
def rrf(rankings: list[list[UUID]], k: int = 60, weights: list[float] | None = None) -> list[tuple[UUID, float]]:
    scores = defaultdict(float)
    for i, ranking in enumerate(rankings):
        w = weights[i] if weights else 1.0
        for rank, cid in enumerate(ranking, start=1):
            scores[cid] += w / (k + rank)
    return sorted(scores.items(), key=lambda x: x[1], reverse=True)
```
Also implement weighted-score fusion (min-max normalized, α) for comparison in eval.

### T4.7 Dedupe
Drop exact `content_hash` duplicates and near-duplicates (cosine > 0.97 between candidate embeddings); keep highest-ranked; collapse multiple versions of the same document to the effective version for `as_of`.

### T4.8 Reranking (`ai/retrieval/rerank.py`)
`RerankProvider` interface → model-server `/rerank` (bge-reranker-v2-m3) for top 50 fused candidates; also `CohereRerankProvider`/`NoopReranker` adapters. Timeout 1.5s → on failure fall back to fused order and mark `rerank_degraded=true` in trace.

### T4.9 Threshold & sufficiency
Calibrate on the golden set: choose reranker score threshold maximizing F1 between "has relevant chunk" and "unanswerable" cases. `sufficient_evidence = max_score ≥ threshold`. This feeds abstention in Phase 5.

### T4.10 Context selection (`ai/retrieval/context_builder.py`)
Greedy selection by rerank score under constraints:
- token budget (default 6,000 tokens of evidence; from model registry context window minus prompt and output reserve);
- max 3 chunks per document unless intent is `summarize`/single-document;
- **parent expansion**: for small child chunks, include parent section or neighbours (ordinal ±1) if budget allows;
- prefer current effective versions; if conflicting versions both appear, keep both and tag `version_conflict`;
- drop expired documents unless `as_of` requests history;
- MMR (λ=0.7) for diversity on broad queries.
Each selected chunk gets a stable source label `S1..Sn` and full provenance (doc title, version, page range, section path).

### T4.11 Advanced strategies (implemented behind flags, adopted only with eval evidence)
Multi-query (3 paraphrases, fused via RRF), HyDE, contextual compression (extract relevant sentences with LLM or a sentence-scorer), temporal retrieval (`as_of` filters on effective/expiry date and version validity), multilingual (bge-m3 is cross-lingual; evaluate), multi-index (search per collection/workspace then fuse).

### T4.12 Search API (`POST /search`)
Returns document-level results (group chunks by document, best chunk snippet with `ts_headline` highlights), facets (department, type, date, classification visible to user), pagination. Uses the same retrieval engine with rerank optional (`mode=fast|accurate`).

## 4.3 Evaluation harness (build now)

### Corpus & golden dataset
- `evaluation/datasets/corpus/`: ~150 synthetic but realistic company documents for the seeded tenants (HR handbook 2025 and 2026 versions, leave procedure, expense policy, refund policy, finance quarterly reports, engineering runbooks, legal contracts, a restricted salary bands document, a document containing a prompt-injection payload, multilingual docs). Generate drafts with an LLM, then **human-edit**; store as source files so they go through real ingestion.
- `golden_v1.jsonl`: start with 150 cases across all 12 categories from the blueprint (factual, multi-doc, semantic, exact keyword, multi-hop, unanswerable, ambiguous, conflicting, temporal, security, adversarial, multilingual). Each case: `question, persona (user to run as), expected_answer, expected_doc_ids, expected_chunk_ids (or doc+section), must_abstain, must_not_retrieve_doc_ids`.
- Labeling tool: a small admin page (Phase 6) or a script that shows top-20 candidates for a query and lets you mark relevant chunks (graded 0–3 for nDCG).

### Retrieval metrics (`evaluation/metrics/retrieval.py`)
Recall@K, Precision@K, MRR, nDCG@K (graded), hit-rate, plus **unauthorized_retrieval_count** (any retrieved chunk the persona cannot access — must be 0) and per-category breakdowns. Implement with unit tests on hand-computed examples.

### Runner
`python -m evaluation.run --suite retrieval --config configs/retrieval/default.yaml` → runs each case as its persona through the real retrieval service (DB with ingested corpus), stores `eval_runs`/`eval_results`, writes `evaluation/reports/<run_id>.md` + JSON. `--compare <run_id>` prints deltas.

### Experiments to run and record (in `docs/experiments/retrieval.md`)
1. Vector only vs keyword only vs hybrid RRF vs hybrid weighted.
2. With vs without reranker; rerank top-20 vs top-50.
3. Chunkers: fixed 400/50 vs recursive vs structure-aware vs parent-child; sizes 200/400/800.
4. Contextual header on/off.
5. ef_search 40/100/200 (recall vs latency).
6. Multi-query / HyDE on/off.

## 4.4 Tests
- Unit: RRF math, dedupe, MMR, context budget packing, threshold logic.
- Integration: permission predicate applied in both branches (test with a user who lacks access to the top-scoring doc — it must not appear anywhere in candidates); deleted doc never returned; `as_of` returns the old policy.
- Performance: retrieval p95 < 800 ms at 1M chunks on dev hardware (seed synthetic chunks with random vectors for the load shape).

## 4.5 Exit gate
- [ ] Golden retrieval suite: Recall@5 ≥ 0.90, MRR ≥ 0.80 overall; no category below 0.75 Recall@5.
- [ ] Unauthorized retrieval = 0 across all personas.
- [ ] Experiment report committed with the chosen default config justified by numbers.
- [ ] `make eval` runs in CI on a small smoke subset (30 cases) using the real local embedding model and reranker (CPU), not the fake provider.
