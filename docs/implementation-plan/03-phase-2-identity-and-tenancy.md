# Phase 2 — Identity, Tenancy, RBAC/ABAC and Audit (≈2 weeks)

**Goal:** a secure multi-tenant, multi-user application. Every request has an authenticated identity, a tenant, and every resource access is authorized by one central permission service and recorded.

## 2.1 Authentication

### Browser auth model (ADR-013)
- Backend-for-frontend pattern: the browser holds an **HttpOnly, Secure, SameSite=Lax** session cookie (`eap_session`, opaque random 256-bit ID). No tokens in `localStorage`.
- Session record in `sessions` + Redis cache (`session:{id}` → user/tenant/roles, TTL 15 min, refreshed on activity).
- Absolute lifetime 12 h, idle timeout 30 min (tenant-configurable). Rotation on login, privilege change and MFA step-up.
- CSRF: double-submit token header `X-CSRF-Token` on state-changing requests.
- Service-to-service and API keys: short-lived JWT (RS256, 5 min) signed by the backend; keys rotated via JWKS.

### T2.1 Local login
- `argon2id` password hashing (`argon2-cffi`, memory 64 MB, t=3).
- Login rate limit: 5/min per IP+email, exponential lockout after 10 failures (Redis).
- Uniform error message & timing for unknown user vs wrong password.
- Password policy: min 12 chars, breached-password check via k-anonymity (HIBP range API) — optional toggle.
- Password reset: single-use token (hash stored), 30 min expiry, email via SMTP (Mailpit in dev). All sessions revoked on reset.

### T2.2 MFA
- TOTP (`pyotp`) enroll → QR → verify → 10 one-time recovery codes (hashed).
- Tenant policy `mfa_required_roles` (e.g. admins must have MFA).
- Optional: WebAuthn/passkeys via `webauthn` library (V2).

### T2.3 SSO (OIDC)
- `authlib` OIDC client; per-tenant IdP config (`tenant_settings.oidc`: issuer, client_id, client_secret_ref, group claim).
- Test with **Keycloak** container in dev (add to compose profile `sso`); production targets Entra ID / Okta / Google Workspace.
- JIT provisioning: on first login create user in tenant; map IdP groups → `groups` → roles via `idp_group_mappings` table.
- SCIM 2.0 endpoints (`/scim/v2/Users`, `/Groups`) for automated provisioning — V2.

### T2.4 Session/device management
- `GET /auth/sessions` lists device, IP (truncated), last seen; user can revoke; admin can revoke all for a user.

## 2.2 Tenant resolution
- Tenant comes **only** from the authenticated session (never from a header or body).
- Platform admins switching tenant context get an explicit, audited `acting_tenant_id`.
- `RequestContext` built in a dependency:
```python
@dataclass(frozen=True)
class RequestContext:
    request_id: str
    tenant_id: UUID
    user_id: UUID
    roles: frozenset[str]
    permissions: frozenset[str]
    department_id: UUID | None
    group_ids: frozenset[UUID]
    project_ids: frozenset[UUID]
    clearance: int            # 0 public .. 3 restricted
    principals: frozenset[str]  # "user:<id>", "group:<id>", "dept:<id>", "role:<name>", "tenant:*"
```
- `get_session(ctx)` executes `SET LOCAL app.tenant_id` and `SET LOCAL app.user_id`.

## 2.3 Authorization

### RBAC
Seed permissions (examples): `chat.use`, `search.use`, `documents.read`, `documents.upload`, `documents.manage`, `documents.acl.manage`, `users.manage`, `roles.manage`, `departments.manage`, `models.manage`, `prompts.manage`, `pipelines.view`, `pipelines.manage`, `evaluations.run`, `audit.view`, `cost.view`, `settings.manage`, `analytics.query`, `reports.generate`, `workflows.approve`, `conversations.share`.

System roles: `employee`, `department_manager`, `knowledge_manager`, `auditor`, `tenant_admin`, `platform_admin`.

### ABAC
`access_policies.condition` is a small JSON expression language evaluated by `app/domain/policy.py`, e.g.:
```json
{"all": [
  {"attr": "resource.classification", "op": "<=", "value": {"attr": "subject.clearance"}},
  {"any": [
    {"attr": "resource.department_id", "op": "==", "value": {"attr": "subject.department_id"}},
    {"attr": "resource.acl_principals", "op": "intersects", "value": {"attr": "subject.principals"}}
  ]}
]}
```
Rules: explicit **deny wins**; default deny; policies evaluated in priority order. No `eval`, no arbitrary code.

### T2.5 `PermissionService` (single choke point)
```python
class PermissionService:
    def require(self, ctx, permission: str) -> None            # RBAC, raises Forbidden + audits
    async def can_access_document(self, ctx, doc, action) -> bool  # RBAC + ACL + ABAC
    def retrieval_filter(self, ctx) -> RetrievalFilter          # SQL predicate used by search (Phase 4)
    async def filter_documents(self, ctx, ids) -> set[UUID]     # bulk check for citations/tools
```
The **same** document rule must be expressed in two forms that are tested for equivalence: (1) Python predicate for single objects, (2) SQL predicate for retrieval. Add a property-based test (Hypothesis) that generates random users/docs and asserts both agree.

Retrieval SQL predicate:
```sql
c.tenant_id = :tenant_id
AND c.is_active
AND c.classification <= :clearance
AND c.acl_principals && :principals   -- text[] overlap, GIN-indexed
AND d.status = 'published'
AND (d.expiry_date IS NULL OR d.expiry_date >= :as_of)
```

### T2.6 FastAPI wiring
- Dependency `require_permission("documents.upload")`.
- Object-level checks inside services (never only in routers).
- Return **404 (not 403)** for documents the user cannot see, to avoid existence disclosure.

## 2.4 Audit logging
- `AuditService.record(ctx, action, resource_type, resource_id, outcome, metadata)` — writes asynchronously through a bounded in-process queue flushed every 1s (and synchronously for security-critical actions: login, role change, ACL change, export, deletion).
- Actions to audit: login success/failure, logout, MFA changes, session revoke, user/role/department/policy CRUD, document upload/update/delete/ACL change/download/preview, permission denials, chat message (IDs only), export, model/prompt changes, evaluation runs, workflow approvals, tenant settings changes.
- Metadata never contains prompt text or document content.

## 2.5 Admin APIs & quotas
- CRUD for users (invite flow with email link), roles (custom tenant roles from permission set), departments (tree), groups, policies.
- `QuotaService`: Redis token buckets per tenant/user for requests/min; monthly token & cost counters (checked before each LLM call; hard stop returns 429 with Problem Details `quota_exceeded`).
- Global rate limiting middleware (`/chat/stream` 20/min/user default).

## 2.6 Security headers & hardening
- `Strict-Transport-Security`, `Content-Security-Policy` (set in Next.js), `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy`.
- Request body size limits (JSON 1 MB, upload stream limit per tenant config).
- CORS restricted to frontend origin.

## 2.7 Tests
- Unit: password hashing, lockout, TOTP, policy evaluator (table-driven), Python-vs-SQL predicate equivalence (Hypothesis).
- Integration: login → session cookie → `/users/me`; expired/revoked session → 401; CSRF missing → 403; cross-tenant ID access → 404; RLS still blocks if app filter is deliberately removed (test with a raw query).
- Security: session fixation, brute force lockout, JWT `alg=none`/tampered signature rejected, IDOR sweep over every `{id}` endpoint with a second tenant's IDs.

## 2.8 Exit gate
- [ ] Users of 3 seeded tenants can log in (local + Keycloak OIDC) with MFA.
- [ ] IDOR sweep test: 0 cross-tenant reads/writes across all endpoints.
- [ ] Predicate-equivalence property test passes 10,000 examples.
- [ ] Every admin mutation produces an audit row; audit table is append-only.
