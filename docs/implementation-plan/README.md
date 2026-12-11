# Enterprise AI Intelligence Platform — Implementation Plan

This folder is the complete, end-to-end build plan for the platform described in the blueprint.
It turns the blueprint into **ordered phases**, each with concrete tasks, files to create,
code skeletons for the hard parts, tests, and an **exit gate** that must pass before moving on.

Follow the phases in order. Every phase leaves the system in a working, demoable state.

## How to read this plan

| File | Contents |
|---|---|
| [00-decisions-and-conventions.md](00-decisions-and-conventions.md) | Final stack + versions, repo layout, coding conventions, config, ADR list |
| [01-phase-0-scaffold.md](01-phase-0-scaffold.md) | Repo, tooling, docker-compose dev environment, CI skeleton |
| [02-phase-1-data-model-and-contracts.md](02-phase-1-data-model-and-contracts.md) | Full database schema, RLS, API contracts, error model |
| [03-phase-2-identity-and-tenancy.md](03-phase-2-identity-and-tenancy.md) | Auth (local + OIDC), MFA, sessions, RBAC/ABAC, tenants, departments, audit |
| [04-phase-3-ingestion.md](04-phase-3-ingestion.md) | Upload → validate → extract → clean → classify → PII → chunk → embed → index → publish |
| [05-phase-4-retrieval.md](05-phase-4-retrieval.md) | Query understanding, ACL filters, vector + keyword, RRF, reranking, context selection |
| [06-phase-5-generation.md](06-phase-5-generation.md) | Provider abstraction, model registry, prompts, streaming SSE, citations, abstention, guardrails |
| [07-phase-6-frontend.md](07-phase-6-frontend.md) | Next.js employee app + admin console |
| [08-phase-7-agents-analytics-reports.md](08-phase-7-agents-analytics-reports.md) | LangGraph workflows, comparison, summarization, SQL analytics, reports, human approval |
| [09-phase-8-evaluation-testing-security.md](09-phase-8-evaluation-testing-security.md) | Golden dataset, retrieval/generation metrics, release gates, security + load tests |
| [10-phase-9-observability.md](10-phase-9-observability.md) | OpenTelemetry traces, Prometheus metrics, Grafana dashboards, cost accounting, alerts |
| [11-phase-10-infrastructure-devops.md](11-phase-10-infrastructure-devops.md) | Docker images, Kubernetes, Terraform, CI/CD, Argo CD, backups, DR |
| [12-phase-11-advanced-ml.md](12-phase-11-advanced-ml.md) | Classifier + reranker fine-tuning (backprop), LoRA, model routing, GraphRAG, multimodal, drift |
| [13-phase-12-docs-demo-release.md](13-phase-12-docs-demo-release.md) | Documentation set, interview demo script, release checklists, definition of done |

## Phase map and release levels

```
Phase 0  Scaffold & dev env            ─┐
Phase 1  Data model & contracts         │
Phase 2  Identity, tenancy, RBAC/ABAC   │
Phase 3  Ingestion pipeline             ├─ VERSION 1  (core, secure, grounded RAG)
Phase 4  Retrieval engine               │
Phase 5  Generation engine              │
Phase 6  Frontend + admin (core pages)  │
Phase 8a Evaluation + security gates   ─┘
Phase 9  Observability                 ─┐
Phase 7  Agents, analytics, reports     ├─ VERSION 2  (operable, agentic)
Phase 10 Kubernetes, CI/CD, DR         ─┘
Phase 11 Fine-tuning, routing, GraphRAG, multimodal ── ADVANCED
Phase 12 Docs, demo, release            ── runs continuously, finalized at the end
```

Phase 8 (evaluation) is deliberately split: the evaluation *harness* is built right after
retrieval (Phase 4) so every later change is measured. Do not leave evaluation to the end.

## Estimated effort (one developer, full time)

| Phase | Weeks | Cumulative |
|---|---|---|
| 0 Scaffold | 1 | 1 |
| 1 Data model & contracts | 1 | 2 |
| 2 Identity & tenancy | 2 | 4 |
| 3 Ingestion | 3 | 7 |
| 4 Retrieval (+ eval harness) | 2 | 9 |
| 5 Generation | 2 | 11 |
| 6 Frontend + admin | 3 | 14 |
| 8 Evaluation, security, load (V1 gate) | 2 | 16 |
| 9 Observability | 1 | 17 |
| 7 Agents / analytics / reports | 3 | 20 |
| 10 Infra & DevOps | 2 | 22 |
| 11 Advanced ML | 3–6 | 25–28 |
| 12 Docs & demo | continuous + 1 | ~29 |

A team of 3–4 can run frontend, ingestion and infra in parallel after Phase 2 and finish V1 in ~6–8 weeks.

## Global rules that apply to every phase

1. **Authorization is enforced by the backend and the database, never by the LLM or the UI.**
2. **Every tenant-owned row has `tenant_id` and is protected by PostgreSQL RLS.**
3. **Every AI component is versioned** (parser, chunker, embedding model, prompt, LLM config) and that version is stored on the artifacts it produces.
4. **Every pipeline stage is idempotent, retryable, observable and recoverable.**
5. **Every change to an AI component runs the regression evaluation** before merge.
6. **No sensitive content in logs or traces by default** — IDs, counts, hashes, durations only.
7. **A phase is not done until its exit gate passes in CI**, not just on your machine.
