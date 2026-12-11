# Sign-in, permissions and audit

## Sign-in

- The browser holds an `HttpOnly`, `SameSite=Lax` cookie with an opaque token. The database
  stores only its digest. Tokens are rotated on sign-in and MFA, and expire after 12 hours or
  30 idle minutes.
- Writes need the `X-CSRF-Token` header (from the `eap_csrf` cookie) and, when the browser sends
  one, an allowed `Origin`.
- Passwords are hashed with Argon2id. Failed sign-ins look identical, are rate limited and
  lock the account for a growing period.
- TOTP is mandatory for `tenant_admin` and `platform_admin`. Tenants can change the list with
  the `mfa_required_roles` setting, except that platform administrators always need it.
- SSO is OpenID Connect with PKCE. Providers are deployment configuration
  (`EAP_OIDC_PROVIDERS`), so a tenant cannot point the server at its own URLs.

## Authorization

Every `/api/v1` request passes `app/api/deps.py`: a route is public, or needs a session and the
permission listed in `RULES`. A route missing from the table is refused.

A document is readable when it is in the caller's tenant, within their clearance, granted by its
access list or an allow policy, and not hit by a deny policy. `app/services/permissions.py` holds
this rule as Python and as SQL; a property test keeps them equal.

## Audit

Changes and their audit rows are written in one transaction. Refused sign-ins and permission
denials are recorded too. Rows never contain document or prompt text.

## Known limits

| Limit | Planned |
|---|---|
| Sessions are read from PostgreSQL on each request, with no Redis cache | if profiling shows a need |
| Behind the web proxy all clients share one IP address, so per-IP limits are coarse | Phase 10: trusted proxy headers |
| Platform admins can create tenants but cannot yet act inside another tenant, including inviting its first administrator | before onboarding a real customer |
| API keys and service JWTs are not implemented | when a service client exists |
| Token and cost quotas are not enforced | Phase 5, with the first model calls |
| IdP groups map to groups, not directly to roles | later |
| WebAuthn and SCIM | V2 |
