# Changelog

## Unreleased

### Added
- Phase 0 scaffold: FastAPI backend with health, readiness and metrics endpoints, queue
  workers, embedding/rerank model server, Next.js shell, Docker Compose stack, CI.
- Phase 1: database schema and migrations, row-level security, restricted database roles,
  document lifecycle, API contract with 501 stubs, demo seed data.
- Phase 2: local sign-in, TOTP MFA, password reset, OpenID Connect, server-side sessions,
  role and attribute based permissions, organization admin APIs, audit logging, rate limits.
- Phase 3: secure upload, virus scanning, parsing with OCR, structure-aware chunking,
  sensitive-data counts, embeddings, atomic publishing, versions, deletion, outbox relay.
- Phase 4: permission-filtered hybrid search, optional reranking, source selection, search API
  and page, golden-set evaluation.
- Phase 5: chat with streamed, sentence-verified answers and citations, abstention, input and
  output guardrails, Ollama, OpenAI-compatible and Claude providers with fallback, usage and
  cost records, model administration API, chat page.
- Phase 6 (part): admin console (overview, users, roles, departments, groups, policies,
  documents, processing jobs, models, audit, security events, settings), usage and quality
  metrics API, settings page with signed-in devices, cited-page viewer, answer feedback,
  conversation rename and delete, narrow-screen layout.
- Component tests and browser tests for the main journeys, with a CI job.
- Phase 7 (part): document comparison, summary, contradiction and analytics workflows, reports
  with DOCX, XLSX and Markdown export, approval for external reports, Tasks page.
- Phase 8 (part): security tests across all routes, release gates, load test, threat model.
- Phase 9 (part): answer and token metrics; Prometheus, alert and Grafana configuration and
  runbooks (not yet run).
- Phase 10 (part): Kubernetes manifests (never applied), database backup and restore scripts.
- Content health report: expired and expiring documents.
- Demo script and list of limitations.

### Security
- The web proxy now forwards only the API and the health check; it previously also exposed
  `/metrics` and the API documentation.
