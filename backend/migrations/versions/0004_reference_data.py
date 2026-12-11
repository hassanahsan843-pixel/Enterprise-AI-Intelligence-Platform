"""Permissions, system roles and the default local models.

Revision ID: 0004
Revises: 0003
"""

from alembic import op
from sqlalchemy import text

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

PERMISSIONS = {
    "chat.use": "Ask questions",
    "search.use": "Search knowledge",
    "documents.read": "Read authorized documents",
    "documents.upload": "Upload documents",
    "documents.manage": "Update and delete documents",
    "documents.acl.manage": "Change document access",
    "users.manage": "Manage users",
    "roles.manage": "Manage roles",
    "departments.manage": "Manage departments and groups",
    "models.manage": "Manage model configuration",
    "prompts.manage": "Manage prompts",
    "pipelines.view": "View ingestion jobs",
    "pipelines.manage": "Retry and manage ingestion jobs",
    "evaluations.run": "Run evaluations",
    "audit.view": "View audit logs",
    "audit.view_content": "View conversation content during investigations",
    "cost.view": "View cost reports",
    "settings.manage": "Change tenant settings",
    "analytics.query": "Query business data",
    "reports.generate": "Generate reports",
    "reports.share": "Share reports",
    "workflows.approve": "Approve workflow actions",
    "conversations.share": "Share conversations",
}

_EMPLOYEE = ("chat.use", "search.use", "documents.read", "reports.generate", "conversations.share")
ROLES = {
    "employee": _EMPLOYEE,
    "department_manager": (
        *_EMPLOYEE, "documents.upload", "analytics.query", "reports.share", "workflows.approve",
    ),
    "knowledge_manager": (
        *_EMPLOYEE, "documents.upload", "documents.manage", "documents.acl.manage",
        "pipelines.view", "pipelines.manage",
    ),
    "auditor": ("audit.view", "audit.view_content", "cost.view", "pipelines.view"),
    # Deliberately without audit.view_content: administering is not reading conversations.
    "tenant_admin": tuple(p for p in PERMISSIONS if p != "audit.view_content"),
    "platform_admin": tuple(PERMISSIONS),
}  # fmt: skip


def upgrade() -> None:
    bind = op.get_bind()
    for code, description in PERMISSIONS.items():
        bind.execute(
            text(
                "INSERT INTO permissions (id, code, description) "
                "VALUES (gen_random_uuid(), :code, :description)"
            ),
            {"code": code, "description": description},
        )
    for role, codes in ROLES.items():
        bind.execute(
            text("INSERT INTO roles (id, tenant_id, name) VALUES (gen_random_uuid(), NULL, :role)"),
            {"role": role},
        )
        bind.execute(
            text(
                "INSERT INTO role_permissions (tenant_id, role_id, permission_id) "
                "SELECT NULL, r.id, p.id FROM roles r, permissions p "
                "WHERE r.name = :role AND r.tenant_id IS NULL AND p.code = ANY(:codes)"
            ),
            {"role": role, "codes": list(codes)},
        )
    op.execute("INSERT INTO model_providers (id, name) VALUES (gen_random_uuid(), 'local')")
    for purpose, name, dim in (
        ("embedding", "BAAI/bge-m3", 1024),
        ("rerank", "BAAI/bge-reranker-v2-m3", None),
    ):
        bind.execute(
            text(
                "INSERT INTO model_registry (id, tenant_id, purpose, provider_id, model_name, "
                "version, dim, data_policy, status, is_default) "
                "SELECT gen_random_uuid(), NULL, :purpose, id, :name, '1', :dim, "
                "'private_only', 'active', true FROM model_providers WHERE name = 'local'"
            ),
            {"purpose": purpose, "name": name, "dim": dim},
        )


def downgrade() -> None:
    op.execute("DELETE FROM model_registry WHERE tenant_id IS NULL")
    op.execute("DELETE FROM model_providers WHERE name = 'local'")
    op.execute("DELETE FROM role_permissions WHERE tenant_id IS NULL")
    op.execute("DELETE FROM roles WHERE tenant_id IS NULL")
    op.execute("DELETE FROM permissions")
