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
- Edge-case unit tests (workflows, citations, guardrails, query clean-up, privilege rules,
  workflow inputs, exports, request limits) and web tests (event-stream parsing, API client).
- `evaluation/fuzz/fuzz_api.py`: sends boundary and hostile input to every API route.
- New interface: dark "ink and aurora" design system, animated sign-in, page and list
  transitions, scroll reveals, animated dashboard figures, mobile navigation drawer
  (Motion, Lucide icons, Geist font). Respects the system's reduced-motion setting.
- Interactive WebGL2 water surface behind every page (GPU wave simulation stirred by the
  pointer, clicks and raindrops; refraction, caustics, highlights) and a liquid hover on
  cards, panels and main buttons (SVG turbulence, pointer sheen, press ripples). No new
  dependencies; falls back to the CSS background without WebGL2 or with reduced motion.
- Demo script and list of limitations.

### Fixed
- Answers that took more than 5 s to start failed with "network error": redis-py 8 times reads
  out after 5 s by default, shorter than the 15 s blocking read that follows an answer.
- A NUL character in a URL path caused a server error (the audit log could not store it).
  Paths and queries containing NUL are now refused with 400, and audit values are cleaned.
- An oversized request body sent without Content-Length was answered 400 instead of 413.
- Workflow inputs accepted the same document twice and analytics accepted a date range that
  ended before it started.
- Spreadsheet export did not escape cells starting with a tab or carriage return; Markdown
  export let a newline in a title break the heading.
- Citation markers kept a stray comma before them ("each year, [S1].").
- The event-stream reader stopped on CRLF line endings, `data:` without a space, multi-line
  data or one malformed event.
- On phones, wide tables widened the whole page; the chat page scrolled itself on load.
- Invisible characters (zero-width space, bidi controls) in source replaced by escapes.

### Security
- The web proxy now forwards only the API and the health check; it previously also exposed
  `/metrics` and the API documentation.
