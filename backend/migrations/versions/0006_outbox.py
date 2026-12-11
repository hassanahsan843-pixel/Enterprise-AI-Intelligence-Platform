"""Let the outbox relay read events of all tenants, and nothing else.

Revision ID: 0006
Revises: 0005
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE POLICY owner_manage ON outbox_events TO eap_owner USING (true) WITH CHECK (true)"
    )
    # Rows stay locked until the caller's transaction ends, so relays do not collide.
    op.execute(
        """
        CREATE FUNCTION claim_outbox(batch integer)
        RETURNS TABLE (id uuid, tenant_id uuid, event_type text, payload jsonb)
        LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
            SELECT id, tenant_id, event_type, payload FROM outbox_events
            WHERE published_at IS NULL
            ORDER BY created_at
            LIMIT batch
            FOR UPDATE SKIP LOCKED
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION mark_outbox_published(done uuid[]) RETURNS void
        LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
            UPDATE outbox_events SET published_at = now() WHERE id = ANY(done)
        $$
        """
    )
    for signature in ("claim_outbox(integer)", "mark_outbox_published(uuid[])"):
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO eap_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION mark_outbox_published(uuid[])")
    op.execute("DROP FUNCTION claim_outbox(integer)")
    op.execute("DROP POLICY owner_manage ON outbox_events")
