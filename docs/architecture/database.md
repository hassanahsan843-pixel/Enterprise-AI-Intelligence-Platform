# Database

Diagram: [erd.md](erd.md). Models: `backend/app/models/`. Migrations: `backend/migrations/versions/`.

## Roles

| Role | Used by | Row-level security | DDL |
|---|---|---|---|
| `eap_owner` | migrations | applies (forced) | yes |
| `eap_app` | API, workers | applies | no |
| `eap_platform_admin` | seeding, cross-tenant platform jobs | bypassed | no |

The superuser is used only by `db-init` to create extensions and these roles.

## Tenant isolation

1. Every tenant-owned table has `tenant_id` and a forced RLS policy.
2. The application binds the tenant per transaction with `tenant_session()`. Without it, no rows.
3. Foreign-key checks bypass RLS, so references use composite keys `(tenant_id, id)`.
4. References to tables that also hold platform-wide rows are checked by a trigger.

## Rules for new tables

A migration that adds a table must enable and force RLS, add a policy, and grant privileges to
the application roles explicitly. There are no default grants, and a test fails for a table
without RLS.

## Notes

- `audit_logs` and `usage_records` are partitioned by month. Twelve months are created ahead;
  `ensure_monthly_partitions()` must be scheduled before they run out (Phase 10).
- `audit_logs` is append-only: no UPDATE/DELETE privilege, plus a trigger.
- Each embedding model has its own vector table, starting with `chunk_embeddings_bge_m3`.
