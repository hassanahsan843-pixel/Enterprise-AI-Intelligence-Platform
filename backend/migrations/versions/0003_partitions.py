"""Monthly partitions for audit and usage tables; audit log is append-only.

Revision ID: 0003
Revises: 0002
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Partitions get RLS with no policy and no grants: they are reachable only via the parent.
    op.execute(
        """
        CREATE FUNCTION ensure_monthly_partitions(parent text, months_ahead int)
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
        DECLARE
            month_start timestamptz;
            child text;
        BEGIN
            IF parent NOT IN ('audit_logs', 'usage_records') THEN
                RAISE EXCEPTION 'not a partitioned table: %', parent;
            END IF;
            FOR i IN 0..months_ahead LOOP
                month_start := (date_trunc('month', now() AT TIME ZONE 'UTC')
                                + make_interval(months => i)) AT TIME ZONE 'UTC';
                child := parent || to_char(month_start AT TIME ZONE 'UTC', '"_y"YYYY"m"MM');
                IF to_regclass(child) IS NULL THEN
                    EXECUTE format(
                        'CREATE TABLE %I PARTITION OF %I FOR VALUES FROM (%L) TO (%L)',
                        child, parent, month_start,
                        (month_start AT TIME ZONE 'UTC' + interval '1 month') AT TIME ZONE 'UTC');
                    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', child);
                END IF;
            END LOOP;
        END $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION ensure_monthly_partitions(text, int) FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION ensure_monthly_partitions(text, int) TO eap_platform_admin"
    )
    for parent in ("audit_logs", "usage_records"):
        op.execute(f"CREATE TABLE {parent}_default PARTITION OF {parent} DEFAULT")
        op.execute(f"ALTER TABLE {parent}_default ENABLE ROW LEVEL SECURITY")
        op.execute(f"SELECT ensure_monthly_partitions('{parent}', 12)")

    op.execute(
        """
        CREATE FUNCTION reject_modification() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE insufficient_privilege USING MESSAGE = TG_TABLE_NAME || ' is append-only';
        END $$
        """
    )
    op.execute(
        "CREATE TRIGGER trg_audit_logs_append_only BEFORE UPDATE OR DELETE ON audit_logs "
        "FOR EACH ROW EXECUTE FUNCTION reject_modification()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER trg_audit_logs_append_only ON audit_logs")
    op.execute("DROP FUNCTION reject_modification()")
    op.execute("DROP FUNCTION ensure_monthly_partitions(text, int)")
    # The partitions themselves are dropped with their parents by 0001.
