# Phase 9 — Observability, Cost and Alerting (≈1 week; instrumentation hooks added from Phase 0)

**Goal:** for any answer, an operator can see exactly what happened, how long each step took, what it cost, and why it failed — without exposing confidential content.

## 9.1 Stack
`docker-compose.observability.yml` (and Helm `kube-prometheus-stack` + Tempo + Loki in Phase 10):
OTel SDK (backend, workers, model-server, frontend server) → **OTel Collector** (batch, tail sampling, attribute redaction processor) → Tempo (traces) · Prometheus (metrics via remote-write or scrape) · Loki (logs) → Grafana (dashboards, alerts, trace↔log↔metric correlation by `trace_id`).

## 9.2 Tracing
Auto-instrumentation: FastAPI, SQLAlchemy/asyncpg, httpx, Redis, aio-pika/Dramatiq (propagate context through message headers so ingestion and workflow traces link to the originating request).

Manual spans per AI step using OTel **GenAI semantic conventions**:
```
chat.request (request_id, tenant_id, user_id hashed, conversation_id)
├─ auth.authorize
├─ guardrail.input
├─ query.rewrite            gen_ai.request.model, gen_ai.usage.input_tokens/output_tokens
├─ query.intent
├─ embedding.query          gen_ai.operation.name=embeddings
├─ retrieval.vector         candidates=50, ef_search, duration
├─ retrieval.keyword        candidates=47
├─ retrieval.fusion
├─ retrieval.rerank         model, degraded=false
├─ context.build            selected=6, tokens=4821
├─ gen_ai.chat              gen_ai.system, model, temperature, tokens, finish_reason, ttft_ms, retry_count, cost_usd
├─ citation.verify          claims=7, unsupported=0
├─ guardrail.output
└─ db.persist
```
Content policy: spans carry IDs, counts, scores, hashes. Prompt/response content capture is **off** by default; a tenant-level debug flag can enable content capture into a separate restricted store with 7-day retention and audit. Collector `attributes` processor drops any `gen_ai.prompt*`/`gen_ai.completion*` attributes as a second safety net.

Sampling: 100% of errors, abstentions, slow (> 10 s) and evaluation traffic via tail sampling; 10–20% of normal traffic.

`message.trace_id` stored in DB → admin "Answer inspector" links to Tempo.

## 9.3 Metrics (Prometheus, `app/telemetry/metrics.py`)
| Metric | Type | Labels |
|---|---|---|
| `http_requests_total`, `http_request_duration_seconds` | counter/histogram | route, method, status |
| `chat_requests_total` | counter | tenant, intent, outcome(answered/abstained/partial/error/cancelled) |
| `chat_ttft_seconds`, `chat_total_duration_seconds` | histogram | model |
| `retrieval_stage_duration_seconds` | histogram | stage |
| `retrieval_candidates`, `retrieval_max_rerank_score` | histogram | |
| `llm_tokens_total` | counter | tenant, model, purpose, direction(in/out) |
| `llm_cost_usd_total` | counter | tenant, model, purpose |
| `llm_errors_total`, `llm_fallbacks_total`, `circuit_breaker_state` | counter/gauge | provider, model, error_type |
| `citation_unsupported_claims_total` | counter | model, prompt_version |
| `guardrail_triggers_total` | counter | type (injection, pii, leakage) |
| `ingestion_stage_duration_seconds`, `ingestion_jobs_total` | histogram/counter | stage, status |
| `queue_depth`, `queue_oldest_message_age_seconds` | gauge | queue (RabbitMQ exporter) |
| `authz_denials_total` | counter | resource_type, reason |
| `feedback_total` | counter | rating, category |
| `eval_metric` | gauge | suite, metric, category (pushed after each eval run) |
| DB pool, Redis, model-server latency, GPU util (DCGM if GPU) | | |

Avoid high-cardinality labels (no user_id, document_id in metric labels; tenant only if tenant count is bounded — otherwise use exemplars/logs).

## 9.4 Logging
`structlog` JSON → stdout → Loki. Fields: timestamp, level, logger, message, request_id, trace_id, span_id, tenant_id, user_id (hashed in logs), event-specific fields. PII-masking processor (Presidio patterns + allowlist keys) applied before emit. Log levels configurable at runtime.

## 9.5 Cost accounting
`usage_records` (source of truth) + Prometheus counters (real-time). Admin cost API aggregates: per user, department, model, purpose, day; cost per successful answer = cost of all calls in answered requests / answered count; failed-generation cost tracked separately; embedding/rerank internal cost; budget alerts at 50/80/100% of tenant monthly limit (email + admin banner); hard stop at 100% if configured.

## 9.6 Dashboards (provisioned as JSON in `infrastructure/monitoring/grafana/dashboards/`)
1. **System health** — availability, error rate, pod restarts, dependency status.
2. **Performance** — RPS, p50/p95/p99 per route, TTFT, retrieval stage breakdown.
3. **AI quality** — answer/abstain/partial rates, unsupported claim rate, feedback ratio, latest eval metrics over time, guardrail triggers.
4. **AI cost** — spend by tenant/model/purpose, cost per answer, budget burn-down.
5. **Data pipelines** — docs processed/failed by stage, queue depth and age, DLQ size, stage durations.
6. **Security** — authz denials, login failures, lockouts, injection detections, rate-limit hits, admin actions.

## 9.7 Alerts (Prometheus rules + Grafana contact points)
| Alert | Condition |
|---|---|
| APIHighErrorRate | 5xx > 2% for 5 m |
| APILatencySLOBurn | multi-window burn rate on p95 SLO |
| LLMProviderDown | circuit open > 2 m or error rate > 20% |
| TTFTDegraded | p95 TTFT > 5 s for 10 m |
| IngestionBacklog | oldest message age > 15 m |
| IngestionFailuresSpike | failures > 5% of jobs in 30 m |
| DLQNotEmpty | DLQ > 0 for 30 m |
| AbstentionSpike | abstain rate +50% vs 7-day baseline |
| UnsupportedClaimsSpike | unsupported claims rate > 5% |
| AuthzDenialSpike / LoginFailureSpike | anomaly vs baseline |
| CostBudget80 | tenant spend ≥ 80% monthly limit |
| CertificateExpiry, DiskPressure, DBReplicationLag | infra |

Each alert links to a runbook in `docs/runbooks/<alert>.md` (symptom, dashboards, likely causes, mitigation).

## 9.8 Exit gate
- [ ] A single chat request shows one connected trace from browser request through API, retrieval, model call, and the async summary job.
- [ ] Six dashboards provisioned automatically on `make up-obs`.
- [ ] Alert tests: stop the model provider (fake) → LLMProviderDown fires; stop worker → IngestionBacklog fires.
- [ ] Grep test: no document or prompt text present in Tempo/Loki after running the golden suite.
