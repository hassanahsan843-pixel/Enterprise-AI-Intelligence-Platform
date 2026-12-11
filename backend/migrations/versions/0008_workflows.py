"""Workflow runs, approvals and the business records analytics reads.

Revision ID: 0008
Revises: 0007
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

TENANT = "nullif(current_setting('app.tenant_id', true), '')::uuid"
TABLES = ("workflow_runs", "approvals", "business_records")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE workflow_runs (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL
                CONSTRAINT fk_workflow_runs_tenant_id_tenants REFERENCES tenants (id),
            user_id uuid NOT NULL,
            type text NOT NULL CHECK (type IN
                ('compare', 'summarize', 'report', 'analytics', 'contradiction_check')),
            status text NOT NULL DEFAULT 'pending' CHECK (status IN
                ('pending', 'running', 'waiting_approval', 'succeeded', 'failed', 'cancelled')),
            input jsonb NOT NULL,
            result jsonb,
            steps jsonb NOT NULL DEFAULT '[]',
            error text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz,
            CONSTRAINT uq_workflow_runs_tenant_id_id UNIQUE (tenant_id, id),
            CONSTRAINT fk_workflow_runs_tenant_id_user_id FOREIGN KEY (tenant_id, user_id)
                REFERENCES users (tenant_id, id) ON DELETE CASCADE
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_workflow_runs_tenant_id_user_id ON workflow_runs (tenant_id, user_id)"
    )
    op.execute(
        """
        CREATE TABLE approvals (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL
                CONSTRAINT fk_approvals_tenant_id_tenants REFERENCES tenants (id),
            run_id uuid NOT NULL,
            reason text NOT NULL,
            status text NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'approved', 'rejected')),
            decided_by uuid,
            decided_at timestamptz,
            comment text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_approvals_tenant_id_run_id FOREIGN KEY (tenant_id, run_id)
                REFERENCES workflow_runs (tenant_id, id)
                ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX ix_approvals_tenant_id_status ON approvals (tenant_id, status)")
    op.execute(
        """
        CREATE TABLE business_records (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL
                CONSTRAINT fk_business_records_tenant_id_tenants REFERENCES tenants (id),
            dataset text NOT NULL CHECK (dataset IN ('sales', 'expenses', 'headcount')),
            department_id uuid,
            period date NOT NULL,
            value numeric(18, 2) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_business_records_tenant_id_department_id
                FOREIGN KEY (tenant_id, department_id) REFERENCES departments (tenant_id, id)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_business_records_tenant_id_dataset_period ON business_records "
        "(tenant_id, dataset, period)"
    )
    for table in TABLES:
        op.execute(f"CREATE INDEX ix_{table}_tenant_id ON {table} (tenant_id)")
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})"
        )
        op.execute(
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO eap_app, eap_platform_admin"
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE {table}")
