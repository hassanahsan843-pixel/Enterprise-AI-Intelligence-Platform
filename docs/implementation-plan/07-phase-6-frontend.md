# Phase 6 — Frontend: Employee App and Admin Console (≈3 weeks)

**Goal:** a professional, accessible Next.js application covering every employee and administrator screen, wired to the real APIs, with streaming chat and interactive citations.

## 6.1 Architecture

```
frontend/src/
├── app/
│   ├── (auth)/login, forgot-password, reset-password, mfa, sso-callback
│   ├── (app)/chat/[[...conversationId]]
│   ├── (app)/search
│   ├── (app)/documents, documents/[id]
│   ├── (app)/workspace (saved conversations, bookmarks, prompts, exports, workspaces)
│   ├── (app)/workflows/[id]          # Phase 7
│   ├── (app)/settings (profile, preferences, sessions, MFA)
│   └── admin/ overview, users, roles, departments, groups, policies, documents, pipelines,
│              connectors, models, prompts, evaluations, cost, monitoring, security, audit, settings, tenants
├── components/{chat,citations,documents,search,admin,charts,layout,forms,ui}
├── hooks/       useChatStream, useConversation, usePermissions, useDebounce
├── services/    api client per domain (generated types from OpenAPI)
├── stores/      chatStore (zustand), uiStore
├── types/       openapi.d.ts (generated)
└── lib/         sse.ts, auth.ts, format.ts, i18n.ts
```

- Server Components for data-heavy, non-interactive pages (document detail, admin tables first paint); Client Components for chat, forms, charts.
- `middleware.ts` checks session cookie presence → redirect to `/login`; real auth checked by backend on every call.
- Permission-aware UI: `GET /users/me` returns permissions; `<Can permission="documents.upload">` hides controls. **This is UX only**; the backend still enforces.
- i18n with `next-intl` (English + one more language, e.g. Urdu with RTL support) for multilingual requirement.
- Theme: light/dark, design tokens in Tailwind config.
- Accessibility: keyboard navigation, focus management in dialogs, ARIA live region for streaming text, WCAG 2.1 AA contrast; axe checks in Playwright.

## 6.2 Employee screens

### A. Auth
Login (password + "Sign in with SSO" per tenant via email domain discovery), MFA challenge, enroll MFA, forgot/reset password, session-expired modal that preserves draft input, device/session list in settings.

### B. Chat (the core screen)
Layout: left sidebar (conversations: search, new, rename, pin, archive, delete, grouped by date) · centre (messages + composer) · right collapsible citation/document panel.

Composer: multiline, Enter to send/Shift+Enter newline, workspace/document scope chip ("Ask about: Employee Handbook 2026"), saved-prompt picker (`/` command), attachment (ask about an uploaded file — goes through ingestion into a private, user-only scope), voice input (Web Speech API in V1; server Whisper in Phase 11), stop button during generation.

Streaming (`hooks/useChatStream.ts`):
- `fetch` with `ReadableStream` + `eventsource-parser` (EventSource can't POST).
- State machine per message: `idle → submitting → retrieving → streaming → verifying → complete | abstained | cancelled | error`.
- Shows provisional text with a subtle "verifying sources" indicator until `answer_complete`; citations attached on `citations` event.
- Reconnect: on network drop, call `/chat/messages/{id}/events?last_event_id=` with backoff; `client_message_id` prevents duplicate submission.

Message rendering: `react-markdown` + GFM tables + `rehype-sanitize` (strict schema) + Shiki code blocks + copy button; `[S1]` markers rendered as clickable citation chips; abstained/partial/conflict states have distinct visual treatments.

Message actions: copy, regenerate, export (PDF/DOCX), bookmark, share (permission-checked), thumbs up/down → feedback dialog with categories + comment, "view sources", follow-up suggestion chips.

### C. Citations & document viewer
- Citation card: document title, version, department, page, section path, quoted excerpt with highlight, verified badge.
- Click → right panel viewer: PDF via `react-pdf` (pdf.js) opened at the cited page with the quote highlighted (text-layer search); DOCX/PPTX/HTML via server-rendered preview images or HTML preview endpoint. Every open calls `/documents/{id}/preview` which re-checks permission; if revoked show "You no longer have access".

### D. Knowledge search
Search box (keyword or natural language), facets (department, type, date range, classification), result list with highlighted snippets, sort (relevance/date), document detail drawer, "Ask about this document" button.

### E. Documents (for users with upload rights)
Upload wizard: drag-and-drop multi-file → metadata form (department, type, classification limited by clearance, tags, effective/expiry dates) → ACL picker (users/groups/departments search) → submit; live status timeline per file (poll `/documents/{id}/status` or SSE), version history, replace version, delete with confirmation.

### F. Workspace
Saved conversations, bookmarks, custom prompts/templates with variables, exports list (download), workspaces (named document scopes), preferences (language, theme, default workspace).

## 6.3 Admin console

| Page | Content & actions |
|---|---|
| Overview | KPI tiles: active users, questions today, answer rate vs abstain rate, avg latency p95, cost MTD vs budget, ingestion failures 24h, security events 24h; trend charts |
| Users | table with search/filter, invite, disable, reset MFA, assign roles/department/clearance, revoke sessions, view user's audit trail |
| Roles | role list, permission matrix editor (checkbox grid), custom roles |
| Departments / Groups | tree editor, membership management, IdP group mappings |
| Access policies | ABAC policy list + JSON/visual condition builder + "test policy" simulator (pick user + document → allow/deny with explanation) |
| Documents | all tenant documents with status, classification, owner, version; bulk reclassify, ACL edit, reprocess, delete |
| Pipelines | jobs table (stage, status, duration, attempts, error), per-document stage timeline, retry/DLQ requeue, throughput & failure charts |
| Connectors | configure SharePoint/Drive/API connectors, test connection, sync now, sync history |
| Models | providers & models, purpose, params, costs, data policy, set default, fallback chain, health/latency per model |
| Prompts | templates, version history, diff view, draft editor with variable preview, "run evaluation" and activate (blocked unless gate passed) |
| Evaluations | datasets, run evaluation (config picker), run list, run detail (metrics overall + per category, failing cases with retrieved vs expected, judge rationale), compare two runs side by side, labeling UI for relevance judgments |
| Cost | cost by day/model/department/user/purpose, cost per successful answer, budget alerts, export CSV |
| Monitoring | embedded Grafana panels (or native charts from `/admin/metrics`), service health, queue depth |
| Security | denied-access events, injection detections, PII detections, rate-limit hits, flagged documents |
| Audit | searchable audit log (actor, action, resource, outcome, date range), export |
| Answer inspector | open any message's trace: rewritten query, intent, candidates at each stage with scores, selected context, prompt version, model, tokens, citations + support scores, latency waterfall (admin/auditor only, content shown only with `audit.view_content` permission) |
| Settings / Quotas / Tenants | tenant limits, retention policies, MFA requirement, allowed providers; platform-admin tenant management |

Tables use TanStack Table with server-side pagination/sorting; forms use react-hook-form + Zod.

## 6.4 Tests
- Component tests (Vitest + Testing Library): citation chip, markdown sanitizer (XSS payloads like `<img onerror>` and `javascript:` links rendered inert), stream state machine reducer.
- Playwright E2E (against docker-compose stack with fake LLM): login + MFA, upload → published → ask → citations open viewer at page, abstention UI, stop generation, reconnect after offline toggle, admin creates user/role, permission-hidden controls, axe accessibility scan on key pages.
- Visual regression snapshots for chat and admin overview (Playwright screenshots).

## 6.5 Exit gate
- [ ] Full employee journey and admin journey pass in Playwright headless in CI.
- [ ] Lighthouse: performance ≥ 85, accessibility ≥ 95 on `/chat` and `/search`.
- [ ] No XSS from model output or document content (sanitizer tests).
- [ ] Time to first token visible in UI < 2 s after `answer_start` with fake provider.
