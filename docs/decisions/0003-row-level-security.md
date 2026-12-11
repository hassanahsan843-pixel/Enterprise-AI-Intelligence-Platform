# 0003: Row-level security plus composite foreign keys

**Status:** accepted

**Context:** A single missed `WHERE tenant_id = ...` must not expose another company's data.

**Decision:** Forced PostgreSQL RLS keyed on a transaction-local setting, a restricted
application role, composite `(tenant_id, id)` foreign keys, and application-level
authorization on top (Phase 2).

**Consequences:** Every request needs a tenant-bound transaction. Lookups that happen before
the tenant is known (login by tenant slug, API keys) need a narrow, audited path in Phase 2.
