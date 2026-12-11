# Phase 1 — Data Model, Row-Level Security and API Contracts (≈1 week)

**Goal:** the complete schema exists as Alembic migrations with constraints, indexes and RLS; the API contract is written down before features are built.

## 1.1 Schema — all tables

Every tenant-owned table has `tenant_id uuid not null references tenants(id)`, `created_at`, `updated_at`, and (where deletable) `deleted_at`.

### Organization & identity
| Table | Key columns | Constraints / indexes |
|---|---|---|
| `tenants` | id, slug, name, status(active/suspended), plan, data_region, isolation_mode(shared/dedicated_db), settings jsonb | unique(slug) |
| `tenant_quotas` | tenant_id, monthly_token_limit, monthly_cost_limit_usd, storage_limit_gb, max_users, max_docs, requests_per_minute | pk(tenant_id) |
| `departments` | id, tenant_id, name, parent_id (tree), code | unique(tenant_id, code) |
| `users` | id, tenant_id, email (citext), display_name, password_hash nullable, status(active/disabled/invited), department_id, clearance_level smallint, locale, mfa_enabled, external_idp_subject, last_login_at | unique(tenant_id, email); unique(external_idp_subject) |
| `user_mfa` | user_id, totp_secret_enc, recovery_codes_hash[], webauthn_credentials jsonb | |
| `sessions` | id, user_id, tenant_id, refresh_token_hash, user_agent, ip, created_at, last_seen_at, expires_at, revoked_at | index(user_id) |
| `groups` | id, tenant_id, name, source(local/idp) | unique(tenant_id,name) |
| `group_members` | group_id, user_id | pk(group_id,user_id) |
| `projects` | id, tenant_id, name, code | for ABAC project membership |
| `project_members` | project_id, user_id, role | |
| `roles` | id, tenant_id nullable (null = system role), name, description | unique(tenant_id,name) |
| `permissions` | id, code (e.g. `documents.upload`), description | unique(code) — seeded, global |
| `role_permissions` | role_id, permission_id | |
| `user_roles` | user_id, role_id, scope_department_id nullable | |
| `access_policies` | id, tenant_id, name, effect(allow/deny), resource_type, condition jsonb (ABAC expression), priority, enabled | |
| `api_keys` | id, tenant_id, name, key_hash, scopes[], created_by, expires_at, revoked_at | service integrations |

### Documents & knowledge
| Table | Key columns | Constraints / indexes |
|---|---|---|
| `documents` | id, tenant_id, display_id, title, source(upload/sharepoint/gdrive/onedrive/api/db), source_ref, department_id, owner_id, document_type, classification(public/internal/confidential/restricted — ordered smallint), language, status (lifecycle enum), current_version_id, effective_date, expiry_date, tags text[] | unique(tenant_id, source, source_ref); index(tenant_id,status) |
| `document_versions` | id, tenant_id, document_id, version_no, sha256, mime_type, size_bytes, storage_key, uploaded_by, status, parser_version, chunker_version, embedding_model_version, page_count, error jsonb, published_at, superseded_at | unique(document_id, version_no); index(tenant_id, sha256) |
| `document_acl` | id, tenant_id, document_id, principal_type(user/group/department/role/tenant), principal_id, permission(read/manage) | unique(document_id, principal_type, principal_id, permission) |
| `document_jobs` | id, tenant_id, document_version_id, stage, status(pending/running/succeeded/failed/dead), attempt, idempotency_key, started_at, finished_at, duration_ms, error_code, error_detail, worker_id, stage_version | unique(idempotency_key) |
| `document_manifests` | document_version_id, stages jsonb `{stage: {status, version, output_ref, finished_at}}` | pk |
| `document_artifacts` | id, document_version_id, kind(extracted_json/normalized_text/page_images/ocr), storage_key, sha256 | |
| `pii_findings` | id, tenant_id, document_version_id, chunk_id nullable, entity_type, count, action_taken | no raw values stored |
| `chunks` | id, tenant_id, document_id, document_version_id, ordinal, parent_chunk_id, content, content_hash, token_count, page_start, page_end, section_path text[], heading, chunk_type(text/table/image_caption/transcript), metadata jsonb, classification, department_id, acl_principals text[] (denormalized, e.g. `user:<id>`, `group:<id>`, `dept:<id>`, `tenant:*`), is_active bool, tsv tsvector (generated), language | unique(document_version_id, ordinal); GIN(tsv); GIN(acl_principals); btree(tenant_id, is_active, classification) |
| `chunk_embeddings` | chunk_id, tenant_id, embedding_model_id, embedding vector(1024), created_at | pk(chunk_id, embedding_model_id); HNSW (`vector_cosine_ops`, m=16, ef_construction=64) **one partial index per active embedding model** |
| `entities` / `entity_mentions` / `entity_relations` | knowledge-graph tables (Phase 11) | |

> Dimension per model: create a separate `chunk_embeddings_<model_key>` table (or partial index + fixed-dim column) per embedding model so re-embedding with a new model is a side-by-side build followed by an atomic switch.

### Conversations & answers
| Table | Key columns |
|---|---|
| `workspaces` | id, tenant_id, owner_id, name, description, document_filter jsonb |
| `conversations` | id, tenant_id, user_id, workspace_id, title, pinned, archived, created_at, last_message_at, deleted_at; index(tenant_id,user_id,last_message_at desc); FTS on title |
| `conversation_shares` | conversation_id, shared_with_principal, permission(read), created_by |
| `messages` | id, tenant_id, conversation_id, role(user/assistant/system/tool), content, status(streaming/complete/failed/cancelled/abstained), intent, rewritten_query, model_id, prompt_version_id, trace_id, latency_ms, input_tokens, output_tokens, cost_usd, confidence, abstention_reason, created_at |
| `message_retrievals` | message_id, chunk_id, stage(vector/keyword/fused/reranked/selected), rank, score — the full retrieval audit for one answer |
| `citations` | id, tenant_id, message_id, chunk_id (FK, must exist), document_id, document_version_id, page, quote_span, marker (e.g. `[1]`), verified bool, support_score |
| `feedback` | id, tenant_id, message_id, user_id, rating(up/down), categories text[] (incorrect, incomplete, bad_citation, harmful, other), comment, created_at; unique(message_id,user_id) |
| `saved_prompts` | id, tenant_id, owner_id, title, body, variables jsonb, visibility(private/department/tenant) |
| `bookmarks` | user_id, message_id |
| `exports` | id, tenant_id, user_id, source_type(message/report/conversation), format(pdf/docx/xlsx/csv/md), storage_key, status |

### AI configuration
| Table | Key columns |
|---|---|
| `model_providers` | id, name (anthropic/openai/gemini/azure/ollama/local), base_url, credential_ref (secret name, never the key), enabled |
| `model_registry` | id, tenant_id nullable, purpose(chat/embedding/rerank/classify/vision/speech/judge), provider_id, model_name, version, params jsonb (temperature, max_tokens, top_p, timeout, retries), dim (embeddings), cost_input_per_1k, cost_output_per_1k, data_policy(external_allowed/private_only), status(candidate/active/deprecated), is_default |
| `prompt_templates` | id, tenant_id nullable, key (e.g. `rag.answer`), description |
| `prompt_versions` | id, template_id, version, body (Jinja2), variables_schema jsonb, output_schema jsonb, status(draft/active/retired), created_by, eval_run_id (gate evidence) |
| `routing_rules` | (Phase 11) id, tenant_id, condition jsonb, target_model_id, priority |

### Evaluation, ops, governance
| Table | Key columns |
|---|---|
| `eval_datasets` | id, name, version, category_counts jsonb, storage_key |
| `eval_cases` | id, dataset_id, category, question, expected_answer, expected_doc_ids[], expected_chunk_ids[], must_abstain, persona_user_id, language, tags |
| `eval_runs` | id, dataset_id, config jsonb (model ids, prompt version, retrieval config, embedding model), git_sha, status, started_at, finished_at, summary jsonb, gate_passed |
| `eval_results` | run_id, case_id, retrieved_ids[], metrics jsonb, answer, judge_rationale |
| `audit_logs` | id, tenant_id, actor_user_id, actor_type(user/service/agent), action, resource_type, resource_id, outcome(allowed/denied/error), ip, user_agent, request_id, metadata jsonb (no content), created_at — **append-only** (REVOKE UPDATE/DELETE), monthly partitions |
| `usage_records` | id, tenant_id, user_id, department_id, message_id nullable, purpose, model_id, input_tokens, output_tokens, cost_usd, created_at — monthly partitions |
| `outbox_events` | id, aggregate_type, aggregate_id, event_type, payload jsonb, created_at, published_at |
| `workflow_runs` / `workflow_steps` / `approvals` | Phase 7 |
| `connector_configs` / `connector_sync_runs` | Phase 3 |
| `retention_policies` | tenant_id, resource_type, retain_days, action(delete/anonymize) |
| `system_settings` / `tenant_settings` | key, value jsonb |

## 1.2 Row-level security

Migration `0002_rls.py`:

```sql
ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON documents
  USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
  WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid);
-- repeat for every tenant-owned table (generate in a loop in the migration)
```

Roles:
- `eap_owner` — owns schema, runs migrations only.
- `eap_app` — used by API and workers; **NOT** `BYPASSRLS`; no DDL.
- `eap_analytics_ro` — read-only on approved analytics views (Phase 7).
- `eap_platform_admin` — `BYPASSRLS`, used only by audited cross-tenant platform jobs.

The session dependency runs `SET LOCAL app.tenant_id = :tid` inside every transaction. If unset, `current_setting(..., true)` returns NULL and every policy evaluates false → **no rows** (fail closed).

## 1.3 Document lifecycle state machine (`app/domain/lifecycle.py`)

```
uploaded → validating → queued → extracting → cleaning → classifying → chunking
        → embedding → indexing → quality_check → published
validating → rejected (quarantine)
any processing state → failed → (retry) → queued
published → updating → (new version pipeline) → published
published → deleting → deleted
```
Implement as a pure transition table; illegal transitions raise `IllegalTransition`. Unit-test every edge. Only `published` versions with `is_active = true` chunks are retrievable.

## 1.4 API contract (write `docs/api/contract.md` and Pydantic schemas first)

| Area | Endpoints |
|---|---|
| Auth | `POST /auth/login`, `POST /auth/logout`, `POST /auth/refresh`, `POST /auth/mfa/verify`, `POST /auth/mfa/enroll`, `POST /auth/password/forgot`, `POST /auth/password/reset`, `GET /auth/oidc/{provider}/login`, `GET /auth/oidc/{provider}/callback`, `GET /auth/sessions`, `DELETE /auth/sessions/{id}` |
| Me | `GET /users/me`, `PATCH /users/me/preferences` |
| Admin org | CRUD `/admin/users`, `/admin/roles`, `/admin/departments`, `/admin/groups`, `/admin/policies`, `/admin/tenants` (platform admin), `/admin/settings`, `/admin/quotas` |
| Documents | `POST /documents` (multipart, Idempotency-Key), `GET /documents`, `GET /documents/{id}`, `PATCH /documents/{id}` (metadata/classification), `PUT /documents/{id}/acl`, `POST /documents/{id}/versions`, `GET /documents/{id}/status`, `GET /documents/{id}/versions`, `GET /documents/{id}/preview?page=`, `GET /documents/{id}/download`, `DELETE /documents/{id}`, `POST /documents/{id}/reprocess` |
| Connectors | CRUD `/admin/connectors`, `POST /admin/connectors/{id}/sync` |
| Pipelines | `GET /admin/pipelines/jobs`, `POST /admin/pipelines/jobs/{id}/retry`, `GET /admin/pipelines/stats` |
| Search | `POST /search` (hybrid, filters, facets) |
| Chat | `POST /chat/conversations`, `GET /chat/conversations?q=`, `PATCH /chat/conversations/{id}`, `DELETE /chat/conversations/{id}`, `GET /chat/conversations/{id}/messages`, `POST /chat/stream` (SSE), `POST /chat/messages/{id}/cancel`, `POST /chat/messages/{id}/regenerate`, `GET /chat/messages/{id}`, `GET /chat/messages/{id}/trace` (admin), `POST /chat/conversations/{id}/share` |
| Feedback | `POST /feedback` |
| Workspace | CRUD `/workspaces`, `/saved-prompts`, `/bookmarks` |
| Export | `POST /exports`, `GET /exports/{id}` |
| AI admin | CRUD `/admin/models`, `/admin/prompts` + `POST /admin/prompts/{id}/versions/{v}/activate`, `/admin/routing-rules` |
| Evaluation | `GET/POST /admin/evaluations/datasets`, `POST /admin/evaluations/run`, `GET /admin/evaluations/runs`, `GET /admin/evaluations/runs/{id}`, `GET /admin/evaluations/compare?a=&b=` |
| Workflows | `POST /workflows` (compare/summarize/report/analytics), `GET /workflows/{id}`, `GET /workflows/{id}/stream`, `POST /workflows/{id}/cancel`, `GET /approvals`, `POST /approvals/{id}/decision` |
| Ops | `GET /admin/metrics/overview`, `/admin/metrics/cost`, `/admin/metrics/quality`, `/admin/audit-logs`, `/admin/security/events` |

## 1.5 Tasks
- T1.1 SQLAlchemy models for all V1 tables (`models/`), Alembic migrations `0001_core`, `0002_rls`, `0003_indexes`, `0004_partitions`, `0005_seed_permissions`.
- T1.2 `app/domain/lifecycle.py` + tests.
- T1.3 Pydantic schemas for every endpoint above (request + response), stub routers returning `501`.
- T1.4 ERD generated (e.g. `eralchemy` or DBeaver export) into `docs/architecture/erd.png`.
- T1.5 `scripts/seed.py`: 3 tenants (Acme, Globex, Initech), departments (HR, Finance, Engineering, Legal, Sales), roles, ~20 users with varied clearance.

## 1.6 Exit gate
- [ ] `alembic upgrade head` and `downgrade base` both succeed on empty DB.
- [ ] Integration test: with `app.tenant_id` = Acme, `SELECT * FROM documents` never returns Globex rows; with it unset returns 0 rows; insert with wrong tenant fails `WITH CHECK`.
- [ ] `eap_app` cannot `UPDATE`/`DELETE` on `audit_logs`.
- [ ] OpenAPI spec exported; every planned endpoint present (501 allowed).
