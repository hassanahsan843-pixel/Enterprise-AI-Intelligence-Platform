# API contract

Machine-readable: [openapi.json](openapi.json). Every route is implemented; none answers 501.
Connectors of the cloud kinds (SharePoint, Google Drive, OneDrive, API, database) can be
configured, but their sync answers 422: they need credentials and network access this
installation does not have. Folder and S3 connectors sync.

Overload and outages: a full process answers **503** with `Retry-After` (answers and searches
are bounded per process); an unreachable Redis or a dependency whose circuit breaker is open
answers 503 too. Search reports `degraded: ["vector"]` when it fell back to keywords and
`["rerank"]` when reranking was skipped, and sends stage times in `Server-Timing`.

All routes except sign-in, password reset and SSO need the session cookie; writes also need
`X-CSRF-Token`. See [security](../architecture/security.md).

## Conventions

- JSON with snake_case fields. Unknown request fields are rejected (422).
- Pagination: `?cursor=&limit=` returns `{items, next_cursor}`.
- Errors: RFC 9457 `application/problem+json` with `type, title, status, detail, request_id, errors`.
- Every response carries `X-Request-ID`.
- `Idempotency-Key` on uploads; `client_message_id` on chat submissions.
- A resource the caller may not see returns 404, not 403.

## Chat stream (`POST /chat/stream`, server-sent events)

| Event | Data (schema in `app/schemas/chat.py`) |
|---|---|
| `answer_start` | `message_id, conversation_id, request_id` |
| `status` | `stage`: retrieving, generating, verifying |
| `retrieval_complete` | `source_count` |
| `answer_delta` | `text` (only sentences that passed verification) |
| `citations` | `citations[]`: `marker, document_id, title, page, section, quote, verified` |
| `answer_complete` | `status, confidence, usage, content` (`content` is final) |
| `error` | `code, message, retryable` |

A comment line is sent every 15 seconds as keep-alive. To resume after a disconnect, call
`GET /chat/messages/{id}/events?last_event_id=`.
