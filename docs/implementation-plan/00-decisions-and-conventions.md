# 00 — Decisions and Conventions

These decisions are fixed for the whole build. Changing one later requires a new ADR in `docs/decisions/`.

## 1. Final technology stack

| Concern | Choice | Version (pin in lockfiles) | Notes |
|---|---|---|---|
| Frontend | Next.js (App Router) + React + TypeScript | Next 15.x, React 19, TS 5.x | `pnpm` workspace |
| UI kit | Tailwind CSS + shadcn/ui + Radix | latest | accessible primitives |
| Server state | TanStack Query | v5 | |
| Client state | Zustand | v5 | chat stream state, UI prefs |
| Validation (FE) | Zod | v3 | generated from OpenAPI where possible |
| Charts (admin) | Recharts | v2 | |
| Backend | Python + FastAPI + Pydantic v2 | Py 3.12, FastAPI 0.11x | `uv` for dependency management |
| ORM / migrations | SQLAlchemy 2.0 (async) + Alembic | | `asyncpg` driver |
| DB | PostgreSQL + pgvector | PG 16, pgvector 0.7+ | HNSW indexes, `tsvector` FTS |
| Cache / rate limit | Redis | 7.x | |
| Object storage | SeaweedFS S3 gateway (dev) / S3 (cloud) | SeaweedFS 4.57 | `aioboto3`; replaces MinIO, see ADR 0002 |
| Job queue | RabbitMQ + **Dramatiq** workers | RabbitMQ 3.13 | Kafka deferred (ADR-007) |
| Agent orchestration | LangGraph | 0.2+ | Postgres checkpointer |
| Embeddings (default) | `BAAI/bge-m3` (1024-d, multilingual) via sentence-transformers, served by a small embedding service | | swappable via registry; API embeddings supported |
| Reranker (default) | `BAAI/bge-reranker-v2-m3` cross-encoder | | swappable |
| LLM (default) | Provider adapter: Anthropic / OpenAI / Gemini / Azure / Ollama (local) | | chosen per tenant via model registry |
| OCR | Tesseract (via `pytesseract`) + PyMuPDF rendering | | vision-LLM fallback later |
| Malware scan | ClamAV (`clamd` container) | | |
| PII detection | Microsoft Presidio (analyzer + anonymizer) | | |
| Tokenizer | `tiktoken` (OpenAI-style) + HF tokenizer of embedding model | | token-based chunking |
| Observability | OpenTelemetry SDK → OTel Collector → Tempo (traces), Prometheus (metrics), Loki (logs), Grafana | | |
| Testing | pytest, pytest-asyncio, testcontainers, Hypothesis, Playwright, k6 | | |
| Lint / types | Ruff, mypy (strict on `app/`), ESLint, Prettier, tsc --noEmit | | |
| Security scans | Trivy, pip-audit, pnpm audit, gitleaks, Semgrep | | |
| Infra | Docker, Kubernetes (kind locally, EKS/AKS/GKE in cloud), Helm, Terraform, Argo CD | | |
| CI | GitHub Actions | | |

**Why local embedding + reranker by default:** zero per-call cost for re-indexing experiments, works offline,
keeps document content inside your infrastructure. The `EmbeddingProvider` interface lets you switch to
an API embedding model per tenant.

**Fake providers:** every model interface has a deterministic `Fake*` implementation used in unit tests and
CI so the test suite never calls a paid API.

## 2. Repository layout (monorepo)

```
enterprise-ai-platform/
├── frontend/                     # Next.js app (employee + admin)
├── backend/
│   ├── app/
│   │   ├── main.py               # FastAPI app factory
│   │   ├── api/v1/               # routers only: auth, users, tenants, departments, roles,
│   │   │                         #   documents, search, chat, feedback, workspaces, prompts,
│   │   │                         #   models, evaluations, admin, analytics, reports, workflows
│   │   ├── core/                 # config, security, db session, errors, logging, telemetry, rate_limit
│   │   ├── domain/               # pure business rules (no I/O): permissions, lifecycle state machine
│   │   ├── models/               # SQLAlchemy ORM models
│   │   ├── schemas/              # Pydantic request/response models
│   │   ├── repositories/         # DB access, one per aggregate
│   │   ├── services/             # use-cases orchestrating repos + AI
│   │   ├── ai/
│   │   │   ├── providers/        # llm/, embedding/, rerank/, vision/, speech/ + registry.py
│   │   │   ├── prompts/          # template loader, renderer, versioning
│   │   │   ├── query/            # normalize, rewrite, intent, expansion, HyDE
│   │   │   ├── retrieval/        # vector, keyword, fusion, rerank, context_builder
│   │   │   ├── generation/       # rag_answer, structured output, streaming, citations
│   │   │   ├── guardrails/       # input checks, injection detection, output validation, PII
│   │   │   ├── agents/           # LangGraph graphs + tools
│   │   │   └── evaluation/       # metrics, judges, runners
│   │   ├── ingestion/
│   │   │   ├── connectors/       # upload, sharepoint, gdrive, onedrive, http_api, database
│   │   │   ├── validators/
│   │   │   ├── parsers/          # pdf, docx, pptx, xlsx, csv, html, md, txt, image, audio, email
│   │   │   ├── cleaners/
│   │   │   ├── classifiers/
│   │   │   ├── pii/
│   │   │   ├── chunkers/
│   │   │   ├── enrichment/
│   │   │   ├── embeddings/
│   │   │   ├── indexing/
│   │   │   ├── quality/
│   │   │   └── pipeline.py       # stage registry + manifest handling
│   │   ├── workers/              # dramatiq actors: ingestion, evaluation, sync, outbox relay, retention
│   │   └── telemetry/
│   ├── migrations/               # Alembic
│   ├── tests/{unit,integration,e2e,security}/
│   └── pyproject.toml
├── services/
│   └── model-server/             # FastAPI service hosting embedding + reranker models (GPU-optional)
├── ml/                           # training & experiments, never imported by backend
│   ├── datasets/ training/ fine_tuning/ experiments/ model_registry/
├── evaluation/
│   ├── datasets/ (golden_v1.jsonl, security_v1.jsonl, corpus/)
│   ├── retrieval/ generation/ security/ regression/ metrics/ reports/
├── infrastructure/
│   ├── docker/ kubernetes/helm/ terraform/ monitoring/ ci-cd/
├── docs/ (architecture, api, security, testing, deployment, decisions, implementation-plan)
├── scripts/                      # seed data, dev helpers
├── docker-compose.yml
├── docker-compose.observability.yml
├── Makefile
└── README.md
```

## 3. Backend layering rules

```
api  →  services  →  repositories  →  models (DB)
            ↓
           ai / ingestion  (call repositories, never api)
domain  ←  used by everyone, imports nothing with I/O
```

- Routers contain no business logic: parse → call one service → return schema.
- Services receive a `RequestContext` (user, tenant, roles, attributes, request_id, trace) — never read globals.
- Repositories always take `ctx` and apply tenant scoping (belt) on top of RLS (braces).
- All I/O is async. CPU-heavy work (parsing, OCR, embedding) runs in workers, never inside the API process.

## 4. Configuration

- `pydantic-settings` `Settings` class in `app/core/config.py`; env prefix `EAP_`.
- `.env.example` committed; `.env` git-ignored.
- Secrets never in code or ConfigMaps: local `.env`, cloud = Kubernetes Secrets fed by External Secrets Operator from the cloud secret manager.
- Runtime-tunable values (rate limits, quotas, retrieval top-k, model selection) live in DB tables (`system_settings`, `tenant_settings`, `model_registry`) and are cached in Redis with 60s TTL.

## 5. Identifiers, time, money

- Primary keys: UUIDv7 (time-ordered) generated in Python (`uuid6` package). Human-readable codes (`DOC-1001`) are a separate `display_id` column.
- Timestamps: `timestamptz`, always UTC; API emits RFC 3339.
- Money/cost: `numeric(14,6)` USD; token counts `integer`.

## 6. API conventions

- Base path `/api/v1`. JSON, snake_case fields.
- Pagination: cursor-based `?cursor=&limit=` → `{items, next_cursor}`.
- Errors: RFC 9457 Problem Details `{type, title, status, detail, instance, request_id, errors[]}`.
- Every response has `X-Request-ID`; clients may send `Idempotency-Key` on POSTs that create resources (stored 24h in Redis + DB).
- OpenAPI spec generated by FastAPI, exported to `docs/api/openapi.json` in CI; frontend types generated with `openapi-typescript`.

## 7. Git & quality conventions

- Trunk-based: short-lived branches `feat/…`, `fix/…`; PRs required; squash merge.
- Conventional Commits.
- Pre-commit: ruff, ruff-format, mypy (changed files), prettier, eslint, gitleaks.
- Coverage target: 80% lines on `backend/app/domain`, `services`, `ai/retrieval`, `ingestion`; security tests are mandatory, not counted toward the %.

## 8. ADRs to write (in `docs/decisions/`)

| ADR | Decision |
|---|---|
| 001 | Modular monolith over microservices |
| 002 | PostgreSQL + pgvector instead of a dedicated vector DB |
| 003 | RLS + application authorization (defence in depth) for multi-tenancy |
| 004 | Provider abstraction + DB-backed model registry |
| 005 | Local embedding/reranker models served by `model-server` |
| 006 | Dramatiq on RabbitMQ with transactional outbox |
| 007 | Kafka deferred until event streaming need is proven |
| 008 | RRF hybrid fusion + cross-encoder reranking |
| 009 | SSE for chat streaming |
| 010 | LangGraph for stateful workflows; deterministic workflows before autonomous agents |
| 011 | Citation verification against retrieval results (never trust model-emitted citations) |
| 012 | OpenTelemetry GenAI semantic conventions; no content in spans by default |
| 013 | Session cookies (BFF) for browser, JWT for service-to-service |
| 014 | Helm + Argo CD GitOps deployment |
