# Web application

Next.js app in `frontend/`. It calls the API through the `/backend` proxy, validates responses
with Zod and sends the CSRF token on changes. Hiding a control is only a convenience: the API
enforces every permission.

The admin list pages share one component (`components/admin/resource.tsx`) driven by
`components/admin/sections.ts`; add a section there to add a page. Everything from the server,
including model output and document text, is rendered as plain text.

## Tests

- Component tests (Vitest and Testing Library): `pnpm test`. They cover the stream reader,
  form conversion, and that model output and document text are never rendered as markup.
- Browser tests (Playwright, Chromium): `.\dev.ps1 e2e` or `make e2e`. They run against the
  real stack with a scripted model in place of Ollama, in a throwaway tenant: upload, cited
  answer and cited page, abstention, stopping, hidden controls, markup in documents, and the
  administrator journey with MFA enrolment. The tenant is left in the development database.

## Phase 6: not built yet

- Lighthouse and automated accessibility (axe) checks, the time-to-first-token measurement,
  visual snapshots, and browser tests for SSO and a dropped connection. The exit gate cannot
  be claimed without the first two.
- Admin pages for prompts, evaluations, connectors, tenants and the answer inspector. The
  first three also lack their APIs.
- Workspace page (workspaces, bookmarks, saved prompts, exports): the APIs do not exist yet.
- Markdown rendering, a second language, a theme switch, PDF page rendering, conversation
  search, pin and archive, MFA management in settings.
- Editing a group's members: delete and create the group instead. Choice lists in admin forms
  show at most 100 entries.
