"""Session state, MFA replay protection and the narrow pre-tenant lookups.

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

CURRENT_TENANT = "nullif(current_setting('app.tenant_id', true), '')::uuid"
CURRENT_USER = "nullif(current_setting('app.user_id', true), '')::uuid"


def upgrade() -> None:
    op.add_column(
        "sessions", sa.Column("mfa_state", sa.Text(), server_default="ok", nullable=False)
    )
    op.create_check_constraint(
        "mfa_state_allowed", "sessions", "mfa_state IN ('ok', 'verify', 'enroll')"
    )
    op.add_column("user_mfa", sa.Column("last_totp_step", sa.BigInteger(), nullable=True))
    op.add_column(
        "users",
        sa.Column(
            "preferences",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )

    # The functions below run as eap_owner, which is still subject to row-level security.
    op.execute("CREATE POLICY owner_manage ON tenants TO eap_owner USING (true) WITH CHECK (true)")

    # Login must find a company before any tenant is bound. Exposes id and status only.
    op.execute(
        """
        CREATE FUNCTION auth_tenant_by_slug(wanted text)
        RETURNS TABLE (id uuid, status text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
            SELECT id, status FROM tenants WHERE slug = wanted
        $$
        """
    )

    # Cross-tenant administration. The database re-checks that the caller bound to this
    # transaction really holds the platform_admin role.
    op.execute(
        f"""
        CREATE FUNCTION assert_platform_admin() RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM user_roles ur JOIN roles r ON r.id = ur.role_id
                WHERE ur.tenant_id = {CURRENT_TENANT} AND ur.user_id = {CURRENT_USER}
                  AND r.tenant_id IS NULL AND r.name = 'platform_admin'
            ) THEN
                RAISE insufficient_privilege USING MESSAGE = 'platform administrator required';
            END IF;
        END $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION platform_list_tenants() RETURNS SETOF tenants
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
        BEGIN
            PERFORM assert_platform_admin();
            RETURN QUERY SELECT * FROM tenants ORDER BY id;
        END $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION platform_save_tenant(
            tenant uuid, new_slug text, new_name text, new_status text)
        RETURNS SETOF tenants
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
        BEGIN
            PERFORM assert_platform_admin();
            RETURN QUERY
                INSERT INTO tenants AS t (id, slug, name, status)
                VALUES (tenant, new_slug, new_name, new_status)
                ON CONFLICT (id) DO UPDATE
                    SET slug = excluded.slug, name = excluded.name,
                        status = excluded.status, updated_at = now()
                RETURNING t.*;
        END $$
        """
    )
    for signature in (
        "auth_tenant_by_slug(text)",
        "assert_platform_admin()",
        "platform_list_tenants()",
        "platform_save_tenant(uuid, text, text, text)",
    ):
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO eap_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION platform_save_tenant(uuid, text, text, text)")
    op.execute("DROP FUNCTION platform_list_tenants()")
    op.execute("DROP FUNCTION assert_platform_admin()")
    op.execute("DROP FUNCTION auth_tenant_by_slug(text)")
    op.execute("DROP POLICY owner_manage ON tenants")
    op.drop_column("users", "preferences")
    op.drop_column("user_mfa", "last_totp_step")
    op.drop_constraint("ck_sessions_mfa_state_allowed", "sessions")
    op.drop_column("sessions", "mfa_state")
