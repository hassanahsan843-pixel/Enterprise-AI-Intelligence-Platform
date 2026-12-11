# API contract

Machine-readable: [openapi.json](openapi.json). Sign-in, organization administration,
audit logs, documents and pipeline administration work. Other routes check permissions, validate input and return **501**.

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
