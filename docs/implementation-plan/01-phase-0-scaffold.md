# Phase 0 — Scaffold and Development Environment (≈1 week)

**Goal:** one command (`make up`) starts every dependency; backend and frontend boot, connect, pass health checks, and CI runs on every push.

## 0.1 Prerequisites (Windows dev machine)

- Docker Desktop with WSL2 backend (allocate ≥ 8 GB RAM, 4 CPU).
- Python 3.12 + `uv`; Node 20 LTS + `pnpm`; `make` (via Git Bash or `choco install make`); `kubectl`, `kind`, `helm`, `terraform` (needed in Phase 10).
- Recommended: develop inside WSL2 (`/home/<you>/enterprise-ai-platform`) — bind mounts and file watching are much faster than from `C:\`.

## 0.2 Tasks

### T0.1 Initialize the repository
- `git init`, create the layout from `00-decisions-and-conventions.md §2` with `.gitkeep` files.
- Root files: `README.md`, `.gitignore` (Python, Node, `.env`, `*.pt`, `data/`), `.editorconfig`, `.pre-commit-config.yaml`, `Makefile`, `LICENSE`.

### T0.2 Backend skeleton
- `backend/pyproject.toml` (uv) with groups `main`, `dev`, `ml-local` (torch, sentence-transformers — only for model-server and ml/).
- Main deps: `fastapi uvicorn[standard] pydantic pydantic-settings sqlalchemy[asyncio] asyncpg alembic pgvector redis aioboto3 dramatiq[rabbitmq] httpx tenacity structlog opentelemetry-sdk opentelemetry-instrumentation-fastapi opentelemetry-instrumentation-sqlalchemy opentelemetry-exporter-otlp prometheus-client argon2-cffi pyjwt authlib pyotp python-multipart orjson tiktoken uuid6`.
- `app/main.py` — app factory `create_app()`: CORS, request-ID middleware, exception handlers (Problem Details), routers, lifespan (DB pool, Redis, telemetry init).
- `app/core/config.py` — `Settings`.
- `app/core/db.py` — async engine, `async_sessionmaker`, `get_session` dependency that sets `SET LOCAL app.tenant_id` (filled in Phase 2).
- Endpoints: `GET /healthz` (liveness: process alive), `GET /readyz` (DB, Redis, RabbitMQ, MinIO reachable), `GET /metrics` (Prometheus).
- `structlog` JSON logging with `request_id`, `tenant_id`, `user_id`, `trace_id` bound per request.

### T0.3 Frontend skeleton
- `pnpm create next-app frontend --ts --tailwind --app --eslint`.
- Add shadcn/ui, TanStack Query, Zustand, Zod, `openapi-typescript`, `react-markdown` + `remark-gfm` + `rehype-sanitize`, `shiki`.
- Layout shell with placeholder routes: `/login`, `/chat`, `/search`, `/documents`, `/workspace`, `/settings`, `/admin/*`.
- `src/lib/api.ts` fetch wrapper (credentials: include, Problem-Details parsing, request-ID surfacing).

### T0.4 Model server skeleton (`services/model-server`)
- FastAPI app with `POST /embed {model, texts[]} → {vectors[][], dim, model_version}` and `POST /rerank {model, query, passages[]} → {scores[]}`.
- Loads models lazily, batches requests, exposes `/healthz`, `/metrics`. CPU by default, CUDA if available.
- Dockerfile caches HF models in a volume (`hf-cache`).

### T0.5 docker-compose for development
Services: `postgres` (image `pgvector/pgvector:pg16`), `redis`, `rabbitmq:3-management`, `minio` + `minio-init` (creates buckets `eap-originals`, `eap-derived`, `eap-quarantine`, `eap-exports`), `clamav`, `model-server`, `backend-api`, `worker-ingestion`, `worker-default`, `frontend`, `mailpit` (dev SMTP for password reset).
`docker-compose.observability.yml` (used from Phase 9): `otel-collector`, `prometheus`, `grafana`, `tempo`, `loki`.

All services have healthchecks; `backend-api` `depends_on: condition: service_healthy`.

### T0.6 Makefile targets
```
make up / down / logs / ps
make migrate            # alembic upgrade head
make revision m="..."   # new migration
make seed               # demo tenants, users, documents
make test / test-unit / test-int / test-e2e / test-sec
make lint / fmt / typecheck
make eval               # run evaluation suite (Phase 4+)
make openapi            # export spec + regenerate FE types
```

### T0.7 CI skeleton (`.github/workflows/ci.yml`)
Jobs: `backend-lint` (ruff, mypy), `backend-unit` (pytest), `frontend-lint` (eslint, tsc), `frontend-build`, `secrets-scan` (gitleaks). Cache uv and pnpm. Later phases add jobs.

### T0.8 Documentation stubs
`docs/architecture/overview.md` with the six-layer diagram (Mermaid), `docs/decisions/0001-modular-monolith.md`, `CONTRIBUTING.md`.

## 0.3 Exit gate
- [ ] `make up` from clean clone → all containers healthy in < 5 min (after image pull).
- [ ] `GET /readyz` returns 200 with each dependency `ok`.
- [ ] Frontend renders the shell and calls `/healthz` through the API client.
- [ ] `POST /embed` returns 1024-d vectors for bge-m3.
- [ ] CI is green on main.
