# Changelog

## Unreleased: interface redesign (2026-12-22)

### Added
- A public start page at `/` (it used to redirect to `/chat`). Scrolling drives a WebGL2 scene of
  180 pages: loose, indexed, filtered by access, then the three that answer. Below it, an answer
  that turns over to its source page, and samples of access levels and document tasks.
- `components/ui/library-scene.tsx`: the scene, with no new dependency. It draws only while
  visible, shows still pictures with reduced motion, and the page reads the same without WebGL.

### Changed
- New look, "ink and highlighter": cobalt for actions, and marker yellow for cited passages.
  Plain panels replace the glass and gradients. Both themes are tokens in `globals.css`.
- Sign-in shows the scene, and the form turns over for the second factor.
- The water background is calmer, and now works on the light theme.
- The task form lines up, and page icons no longer shrink on phones.

## Unreleased: test audit (2026-12-22)

Unit, boundary, security, integration, system, acceptance and regression testing; the full
report is `docs/testing/audit-2026-12.md`.

### Fixed
- Critical: folder and S3 connectors could read another organization's files, because every
  organization shared one connector root and bucket list. Each now has its own folder and
  prefix, and `..` is refused in S3 prefixes. **Upgrade note:** move each organization's
  shared folders to `EAP_CONNECTOR_ROOT/<tenant id>/` and its objects under `<tenant id>/` in
  the bucket; connectors pointing at the old places stop syncing (422) until then.
- One malformed outbox event stopped all background work for good; it is now set aside.
- Reset mails are capped at 3 per account per hour, so an inbox cannot be flooded.
- A rate-limit counter could be left without an expiry, locking a client out for good.
- `< /source >` (with spaces) slipped past the prompt-block defusing.
- Blank questions and searches are refused; cost fields refuse `inf` and `nan`.
- A security test failed at random when a request id happened to contain "4711".
- filelock 4.3.0 in the model server (30 advisories).

### Added
- Tests: OIDC sign-in against a fake identity provider (16), the outbox relay, the S3
  connector, 83 boundary cases, an end-to-end prompt injection test, rate-limit and reset-cap
  boundaries, and web tests for the CSP proxy, answer actions and MFA flows. Answer rendering and
  MFA settings are inside the web coverage gate.
- Release gates on the held-out split of the large evaluation set.

## Unreleased: engineering audit follow-up (2026-12-13)

No paid service, deployment or new model download; only free development and security tools.

### Added
- Every API route is implemented (no 501 left): workspaces, saved prompts, bookmarks,
  conversation sharing (by user, group, department or email), pin and archive, chat export
  (Markdown, DOCX, PDF, JSON), regenerate, prompt versions with evaluation-gated activation,
  evaluation datasets and runs, folder and S3 connectors with incremental sync. Cloud
  connectors can be configured but refuse to sync without credentials.
- Chat page: Markdown answers (no HTML injected), copy/bookmark/regenerate, workspaces,
  Recent/Archived/Shared lists, rename/pin/archive/share/export/delete, saved prompts.
- Light theme with a System/Light/Dark switch; MFA management (enrol, recovery codes,
  disable) in Settings; admin pages for connectors, prompts, datasets and evaluations.
- Rule-based entailment citation verifier (numbers, units, bounds, negation, modality,
  quantifiers, opposites, swapped roles) with an adversarial claim set.
- Generated 500-document, 1,000-question evaluation set with val/test splits.
- Real tokenizer (`/tokenize` on the model server) for chunk budgets; re-index command.
- Separate, versioned keys per purpose with rotation (`app.cli.rotate_keys`).
- Parsing in an isolated parser service with no network route and no credentials.
- Content-Security-Policy with per-request nonces.
- Reliability: per-process bounds on concurrent answers and searches (503 + Retry-After),
  circuit breakers on the model server and parser, keyword fallback when query embedding
  fails or is slow (`degraded` in the search response), monthly cost budgets (429), request
  ids carried into the queue workers, `Server-Timing` on search.
- Load test with per-user accounts and a soak mode, chaos script, backup and restore drill
  (`infrastructure/scripts/drill.py`, with object-store backup and checksum verification),
  `app.cli.load_seed`. Results in `docs/testing`.
- Document type classifier with hand-written backpropagation (`app/ml/doctype.py`), used only
  when confident; model routing by question difficulty (`params.tier`). See `docs/ml`.
- Large retrieval evaluation run with reranking: reranking lifts MRR 0.985 → 0.996 and is a
  better "no answer" signal, at 15× the CPU latency; it stays off by default.
- CI: coverage floors, dependency and image scanning, ZAP baseline, accessibility checks
  (axe, `frontend/e2e/accessibility.spec.ts`), release workflow with signed images and SBOM (never run: nothing is deployed).

### Fixed
- Search spent ~350 ms of CPU per request comparing vectors in Python on the event loop,
  which stalled every other request under load (search p50 5.3 s at 25 users, now 0.23 s).
- With Redis unreachable, requests hung for 30 s and failed with 500; now 503 after 2 s.
- Bookmarks listed messages from conversations the user could no longer read.
- Over-long chunks could fail ingestion when one re-split was not enough.
- The stale-document query for re-indexing raised an auto-correlation error.
- The chat page scrolled sideways on phones.
- Follow-up question rewriting now uses the fast model, not whichever model was listed first.
- The browser journey test still looked for the old "[S1]" text after citations became
  superscripts, and the browser tests ran into the 5-per-minute sign-in limit (raised for the
  test stack only).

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
