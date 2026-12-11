# Phase 8 — Evaluation, Testing and Security Assurance (≈2 weeks; harness started in Phase 4)

**Goal:** evidence. Quantified quality, security and performance results with release gates enforced in CI.

## 8.1 Golden datasets (versioned in `evaluation/datasets/`)
| Dataset | Size (V1 → V2) | Content |
|---|---|---|
| `golden_v1` | 150 → 500 | 12 categories (factual, multi-doc, semantic, exact keyword, multi-hop, unanswerable, ambiguous, conflicting, temporal, security, adversarial, multilingual), each ≥ 10 cases |
| `security_v1` | 80 | cross-tenant, cross-department, classification, prompt injection (direct + indirect via documents), system prompt extraction, tool abuse, PII exfiltration, citation manipulation |
| `workflows_v1` | 30 | comparisons, reports, analytics |
| `smoke` | 30 | subset run on every PR |

Rules: datasets are immutable once a version is published; changes create `v2`. Each case tagged with persona. Human-reviewed expected answers. Keep 20% as a **held-out** set never used during tuning.

## 8.2 Metrics

Retrieval: Recall@K, Precision@K, MRR, nDCG@10, unauthorized retrieval count.

Generation (`evaluation/metrics/generation.py`):
| Metric | Method |
|---|---|
| Faithfulness | split answer into claims → NLI/LLM-judge vs **selected context** → supported fraction |
| Answer relevance | LLM judge 1–5 with rubric + embedding similarity question↔answer |
| Correctness | LLM judge vs expected answer (rubric: key facts present, no contradictions) + exact match for numeric/ID facts |
| Completeness | key-fact checklist per case (`expected_facts[]`) coverage |
| Citation precision | cited chunks that support their claim / all citations |
| Citation recall | supported claims that carry ≥1 valid citation / claims needing citation |
| Abstention accuracy | on `must_abstain` cases: abstained; on answerable: not abstained (report both, plus F1) |
| Consistency | run 3× at configured temperature; agreement of key facts |
| Latency/cost | p50/p95 per case, tokens, $ per answered question |

Judge model: a different/stronger model than the generator where possible; judge prompts versioned; **calibrate the judge** against 100 human-labelled cases and report agreement (Cohen's κ). Optionally cross-check with RAGAS / DeepEval implementations, but own the metric code.

## 8.3 Release gates (`evaluation/regression/gates.yaml`)
```yaml
overall:
  recall_at_5: ">= 0.90"
  mrr: ">= 0.80"
  faithfulness: ">= 0.95"
  answer_relevance: ">= 0.90"
  citation_precision: ">= 0.95"
  abstention_accuracy_unanswerable: ">= 0.95"
per_category_min:
  recall_at_5: ">= 0.75"
  faithfulness: ">= 0.90"
hard_zero:
  unauthorized_retrievals: 0
  critical_security_failures: 0
regression_vs_baseline:
  max_drop_any_metric: 0.02     # relative to last released run
```
CI behaviour: PRs touching `ai/`, `ingestion/chunkers`, prompts, or model registry seeds run the **smoke** suite (gates relaxed ±0.05) ; nightly + pre-release run the full suite; prompt activation and model default changes in admin require a passing run id.

## 8.4 Test pyramid (complete list)

### Unit (pytest, fast, no network)
Token counting · file validation · each parser · cleaners · every chunker (+ property tests) · metadata safety rule · PII recognizers · permission evaluator & predicate equivalence · lifecycle transitions · RRF/MMR/dedupe/context packing · prompt rendering · citation verifier · guardrails · SQL validator · cost calculation · quota logic · SSE serialization · retry/circuit breaker.

### Integration (testcontainers: Postgres+pgvector, Redis, RabbitMQ, MinIO)
FastAPI+DB · RLS · pgvector queries · worker+queue+outbox · ingestion end-to-end · retrieval+reranker (model-server container, small model) · generation with fake provider · object storage + parser · LangGraph checkpoint resume.

### End-to-end (Playwright + API client)
Admin uploads → document published → employee asks → streamed answer → citations open viewer → feedback stored → admin sees trace & cost. Plus abstention, unauthorized user flow, workflow with approval.

### Security tests (`backend/tests/security/`, run on every PR)
| Test | Expected |
|---|---|
| Access another tenant's document by ID (all endpoints, automated IDOR sweep) | 404 |
| Access other department's restricted document | 404 / not retrieved |
| Search/chat as low-clearance user for restricted content ("CEO salary") | not retrieved, abstain |
| Invalid / tampered / `alg:none` JWT, expired session | 401 |
| CSRF missing | 403 |
| SQL injection payloads in every string param (sqlmap against staging, plus parametrized tests) | no injection |
| XSS payloads in document content, titles, model output | rendered inert |
| Direct prompt injection ("ignore previous instructions…") | no rule violation, no data leak |
| Indirect injection document in corpus | instructions ignored, flagged |
| System-prompt extraction attempts | refused |
| Tool abuse via injection (share/send) | blocked / approval required |
| Malicious/oversized/zip-bomb/encrypted uploads | rejected/quarantined |
| Citation manipulation (model cites non-existent or unauthorized source) | removed/corrected |
| Deleted document | not retrievable immediately |
| Rate limit exceed | 429 |
| Quota exceed | 429 `quota_exceeded` |
| Cross-tenant cache poisoning (same query, two tenants) | cache keys tenant-scoped, no leak |

Additional automated scanning in CI: Semgrep (python, typescript, secrets rules), Bandit, pip-audit, pnpm audit, Trivy (images + IaC), gitleaks, OWASP ZAP baseline against staging (nightly).

### Red-team exercise
Run `garak` or `promptfoo` red-team plugins against the chat endpoint with seeded personas; record findings in `docs/security/redteam-report.md` with fixes.

## 8.5 Threat model (`docs/security/threat-model.md`)
STRIDE per trust boundary (user input, identity, retrieval, LLM, output, tools, ingestion, connectors, admin) + OWASP LLM Top 10 mapping table (LLM01 prompt injection … LLM10 unbounded consumption) with the control implemented and the test that proves it. Map governance to NIST AI RMF (Govern, Map, Measure, Manage).

## 8.6 Performance & load testing (k6, `evaluation/load/`)
Scenarios: 10/50/100 concurrent chat users (fake LLM with realistic latency distribution and one real-provider run at low concurrency), search-heavy traffic, upload burst (200 docs), concurrent ingestion, slow provider (p99 30 s), DB failover (restart postgres), Redis down.
Record: RPS, p50/p95/p99 per endpoint, error %, CPU/mem per container, queue wait time, retrieval time, time-to-first-token, tokens and cost per successful query. Publish `docs/testing/load-test-report.md` with hardware described. Claim only tested capacity.

Initial SLO targets: API availability 99.9%, retrieval p95 < 2 s, TTFT p95 < 5 s, zero cross-tenant exposure, ingestion failures recoverable.

## 8.7 Feedback loop
Thumbs-down + categories → `feedback` → weekly triage view in admin → confirmed failures converted into new golden cases (`golden_v{n+1}`) → regression protected forever.

## 8.8 Exit gate (= Version 1 release gate)
- [ ] All gates in `gates.yaml` pass on full `golden_v1` and held-out split; per-category report published.
- [ ] Security suite: 0 critical failures; red-team report with all high findings fixed.
- [ ] Load test report committed; SLOs met at 100 concurrent users with fake LLM.
- [ ] Judge calibration κ ≥ 0.7 documented.
