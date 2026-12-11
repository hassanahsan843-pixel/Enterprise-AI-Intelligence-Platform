"""Row-level security, grants and cross-tenant reference guards.

Revision ID: 0002
Revises: 0001
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

APP_ROLES = "eap_app, eap_platform_admin"
CURRENT_TENANT = "nullif(current_setting('app.tenant_id', true), '')::uuid"

# Rows belong to exactly one tenant.
TENANT_TABLES = (
    "access_policies", "api_keys", "audit_logs", "bookmarks", "chunk_embeddings_bge_m3",
    "chunks", "citations", "connector_configs", "connector_sync_runs", "conversation_shares",
    "conversations", "departments", "document_acl", "document_artifacts", "document_jobs",
    "document_manifests", "document_versions", "documents", "embedding_cache", "exports",
    "feedback", "group_members", "groups", "idempotency_keys", "idp_group_mappings",
    "message_retrievals", "messages", "outbox_events", "password_reset_tokens", "pii_findings",
    "project_members", "projects", "retention_policies", "saved_prompts", "sessions",
    "tenant_quotas", "tenant_settings", "usage_records", "user_mfa", "user_roles", "users",
    "workspaces",
)  # fmt: skip

# tenant_id NULL marks a platform-wide row: readable by all, writable by no tenant.
SHARED_TABLES = (
    "eval_cases", "eval_datasets", "eval_results", "eval_runs", "model_registry",
    "prompt_templates", "prompt_versions", "role_permissions", "roles",
)  # fmt: skip

# Platform reference data without a tenant column: read-only for the application.
GLOBAL_TABLES = ("model_providers", "permissions", "system_settings")

APPEND_ONLY = ("audit_logs",)

# (table, column, referenced table, strict). Foreign keys bypass RLS, so a trigger checks that
# the referenced row belongs to the same tenant. Non-strict also allows platform-wide rows.
REFERENCES = (
    ("user_roles", "role_id", "roles", False),
    ("role_permissions", "role_id", "roles", True),
    ("messages", "model_id", "model_registry", False),
    ("messages", "prompt_version_id", "prompt_versions", False),
    ("chunk_embeddings_bge_m3", "embedding_model_id", "model_registry", False),
    ("embedding_cache", "embedding_model_id", "model_registry", False),
    ("prompt_versions", "template_id", "prompt_templates", True),
    ("eval_cases", "dataset_id", "eval_datasets", True),
    ("eval_runs", "dataset_id", "eval_datasets", False),
    ("eval_results", "run_id", "eval_runs", True),
    ("eval_results", "case_id", "eval_cases", False),
)


def _enable_rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    op.create_foreign_key(
        "fk_documents_current_version",
        "documents",
        "document_versions",
        ["tenant_id", "current_version_id"],
        ["tenant_id", "id"],
    )
    op.execute(
        "CREATE INDEX ix_conversations_title_fts ON conversations "
        "USING gin (to_tsvector('simple'::regconfig, title))"
    )
    op.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLES}")

    for table in TENANT_TABLES:
        _enable_rls(table)
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING (tenant_id = {CURRENT_TENANT}) WITH CHECK (tenant_id = {CURRENT_TENANT})"
        )
        verbs = "SELECT, INSERT" if table in APPEND_ONLY else "SELECT, INSERT, UPDATE, DELETE"
        op.execute(f"GRANT {verbs} ON {table} TO {APP_ROLES}")

    for table in SHARED_TABLES:
        _enable_rls(table)
        own = f"tenant_id = {CURRENT_TENANT}"
        op.execute(
            f"CREATE POLICY shared_read ON {table} FOR SELECT USING (tenant_id IS NULL OR {own})"
        )
        op.execute(f"CREATE POLICY own_insert ON {table} FOR INSERT WITH CHECK ({own})")
        op.execute(
            f"CREATE POLICY own_update ON {table} FOR UPDATE USING ({own}) WITH CHECK ({own})"
        )
        op.execute(f"CREATE POLICY own_delete ON {table} FOR DELETE USING ({own})")
        # Migrations seed platform-wide rows.
        op.execute(
            f"CREATE POLICY owner_manage ON {table} TO eap_owner USING (true) WITH CHECK (true)"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {APP_ROLES}")

    # A tenant sees and edits only itself; creating tenants is a platform operation.
    _enable_rls("tenants")
    op.execute(
        f"CREATE POLICY tenant_self ON tenants USING (id = {CURRENT_TENANT}) "
        f"WITH CHECK (id = {CURRENT_TENANT})"
    )
    op.execute("GRANT SELECT, UPDATE ON tenants TO eap_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON tenants TO eap_platform_admin")

    for table in GLOBAL_TABLES:
        op.execute(f"GRANT SELECT ON {table} TO eap_app")
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO eap_platform_admin")

    op.execute(
        """
        CREATE FUNCTION assert_tenant_ref() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            ref_id uuid;
            ref_tenant uuid;
            ref_found boolean;
        BEGIN
            EXECUTE format('SELECT ($1).%I', TG_ARGV[0]) INTO ref_id USING NEW;
            IF ref_id IS NULL THEN
                RETURN NEW;
            END IF;
            EXECUTE format('SELECT tenant_id, true FROM %I WHERE id = $1', TG_ARGV[1])
                INTO ref_tenant, ref_found USING ref_id;
            IF ref_found IS NOT TRUE
               OR (ref_tenant IS DISTINCT FROM NEW.tenant_id
                   AND (TG_ARGV[2] = 'strict' OR ref_tenant IS NOT NULL)) THEN
                RAISE foreign_key_violation
                    USING MESSAGE = format('%s.%s refers to a row outside the tenant',
                                           TG_TABLE_NAME, TG_ARGV[0]);
            END IF;
            RETURN NEW;
        END $$
        """
    )
    for table, column, referenced, strict in REFERENCES:
        mode = "strict" if strict else "shared"
        op.execute(
            f"CREATE TRIGGER trg_{table}_{column}_tenant BEFORE INSERT OR UPDATE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION assert_tenant_ref('{column}', '{referenced}', '{mode}')"
        )


def downgrade() -> None:
    for table, column, _, _ in REFERENCES:
        op.execute(f"DROP TRIGGER trg_{table}_{column}_tenant ON {table}")
    op.execute("DROP FUNCTION assert_tenant_ref()")
    policies = {"tenants": ("tenant_self",)}
    policies |= {t: ("tenant_isolation",) for t in TENANT_TABLES}
    shared = ("shared_read", "own_insert", "own_update", "own_delete", "owner_manage")
    policies |= {t: shared for t in SHARED_TABLES}
    for table, names in policies.items():
        for name in names:
            op.execute(f"DROP POLICY {name} ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.execute("DROP INDEX ix_conversations_title_fts")
    op.drop_constraint("fk_documents_current_version", "documents", type_="foreignkey")
