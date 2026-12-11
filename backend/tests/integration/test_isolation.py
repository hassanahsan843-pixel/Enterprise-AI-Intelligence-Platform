import uuid
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.core.db import tenant_session
from app.models.documents import Chunk, ChunkEmbeddingBgeM3, Document, DocumentVersion
from app.models.identity import RolePermission, UserRole
from tests.integration.conftest import Org, Roles


async def _titles(roles: Roles, tenant_id: uuid.UUID) -> list[str]:
    async with tenant_session(roles.app_sessions, tenant_id) as db:
        return list(await db.scalars(select(Document.title)))


async def _run(roles: Roles, tenant_id: uuid.UUID, sql: str, **params: Any) -> int:
    async with tenant_session(roles.app_sessions, tenant_id) as db:
        result = await db.execute(text(sql), params)
        return int(getattr(result, "rowcount", 0))


async def test_tenant_sees_only_its_own_rows(roles: Roles, acme: Org, globex: Org) -> None:
    async with tenant_session(roles.app_sessions, acme.tenant_id) as db:
        owners = set(await db.scalars(select(Document.tenant_id)))
        by_id = await db.get(Document, globex.document_id)
    assert owners == {acme.tenant_id}
    assert by_id is None


async def test_no_tenant_means_no_rows(roles: Roles, acme: Org) -> None:
    assert await _titles(roles, acme.tenant_id)
    # Same pooled connection, now without a tenant: the setting is '' rather than NULL.
    async with roles.app.connect() as conn:
        for table in ("documents", "users", "tenants", "departments"):
            assert (await conn.scalar(text(f"SELECT count(*) FROM {table}"))) == 0  # noqa: S608


async def test_cannot_write_into_another_tenant(roles: Roles, acme: Org, globex: Org) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        await _run(
            roles,
            acme.tenant_id,
            "INSERT INTO departments (id, tenant_id, name, code) "
            "VALUES (gen_random_uuid(), :t, 'x', 'X')",
            t=globex.tenant_id,
        )
    for sql in (
        "UPDATE documents SET title = 'stolen' WHERE id = :id",
        "DELETE FROM documents WHERE id = :id",
    ):
        assert await _run(roles, acme.tenant_id, sql, id=globex.document_id) == 0
    assert (await _titles(roles, globex.tenant_id))[0].startswith("secret")


async def test_cannot_reference_another_tenants_row(roles: Roles, acme: Org, globex: Org) -> None:
    """Foreign-key checks bypass RLS, so composite keys have to stop this."""
    with pytest.raises(DBAPIError, match="foreign key"):
        await _run(
            roles,
            acme.tenant_id,
            "UPDATE documents SET department_id = :d WHERE id = :id",
            d=globex.department_id,
            id=acme.document_id,
        )


async def test_cannot_use_another_tenants_role(roles: Roles, acme: Org, globex: Org) -> None:
    with pytest.raises(DBAPIError, match="outside the tenant"):
        async with tenant_session(roles.app_sessions, acme.tenant_id) as db:
            db.add(
                UserRole(
                    tenant_id=acme.tenant_id, user_id=acme.user_id, role_id=globex.custom_role_id
                )
            )


async def test_system_roles_are_read_only_for_tenants(roles: Roles, acme: Org) -> None:
    async with tenant_session(roles.app_sessions, acme.tenant_id) as db:
        employee = await db.scalar(text("SELECT id FROM roles WHERE name = 'employee'"))
        permission = await db.scalar(text("SELECT id FROM permissions WHERE code = 'users.manage'"))
    assert employee is not None
    assert (
        await _run(roles, acme.tenant_id, "UPDATE roles SET name = 'x' WHERE id = :i", i=employee)
        == 0
    )
    assert (
        await _run(
            roles, acme.tenant_id, "DELETE FROM role_permissions WHERE role_id = :i", i=employee
        )
        == 0
    )
    # Widening a system role "just for us" is refused as well.
    with pytest.raises(DBAPIError, match="outside the tenant"):
        async with tenant_session(roles.app_sessions, acme.tenant_id) as db:
            db.add(
                RolePermission(tenant_id=acme.tenant_id, role_id=employee, permission_id=permission)
            )


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO tenants (id, slug, name) VALUES (gen_random_uuid(), 'new', 'new')",
        "INSERT INTO permissions (id, code, description) VALUES (gen_random_uuid(), 'x', 'x')",
        "CREATE TABLE intruder (id int)",
        "ALTER TABLE documents DISABLE ROW LEVEL SECURITY",
        "SELECT * FROM audit_logs_default",
        "SELECT ensure_monthly_partitions('audit_logs', 1)",
    ],
)
async def test_app_role_cannot(roles: Roles, acme: Org, sql: str) -> None:
    with pytest.raises(DBAPIError, match="permission denied|must be owner"):
        await _run(roles, acme.tenant_id, sql)


async def test_audit_log_is_append_only(roles: Roles, acme: Org) -> None:
    await _run(
        roles,
        acme.tenant_id,
        "INSERT INTO audit_logs (tenant_id, action, resource_type, outcome) "
        "VALUES (:t, 'login', 'session', 'allowed')",
        t=acme.tenant_id,
    )
    for sql in (
        "UPDATE audit_logs SET action = 'x'",
        "DELETE FROM audit_logs",
        "TRUNCATE audit_logs",
    ):
        with pytest.raises(DBAPIError, match="permission denied"):
            await _run(roles, acme.tenant_id, sql)
    # Even a role with the privilege is stopped by the trigger.
    with pytest.raises(DBAPIError, match="append-only"):
        async with roles.superuser.begin() as conn:
            await conn.execute(text("DELETE FROM audit_logs"))


async def test_chunk_search_columns_work_and_stay_isolated(
    roles: Roles, acme: Org, globex: Org
) -> None:
    async with tenant_session(roles.app_sessions, acme.tenant_id) as db:
        model_id = await db.scalar(
            text("SELECT id FROM model_registry WHERE purpose = 'embedding' AND is_default")
        )
        version = DocumentVersion(
            tenant_id=acme.tenant_id,
            document_id=acme.document_id,
            version_no=1,
            sha256="0" * 64,
            mime_type="text/plain",
            size_bytes=1,
            storage_key="k",
            uploaded_by=acme.user_id,
        )
        db.add(version)
        await db.flush()
        chunk = Chunk(
            tenant_id=acme.tenant_id,
            document_id=acme.document_id,
            document_version_id=version.id,
            ordinal=0,
            heading="Annual Leave",
            content="Employees request holidays from their manager.",
            content_hash="h",
            token_count=8,
            classification=1,
            acl_principals=["tenant:*"],
        )
        db.add(chunk)
        await db.flush()
        db.add(
            ChunkEmbeddingBgeM3(
                tenant_id=acme.tenant_id,
                chunk_id=chunk.id,
                embedding_model_id=model_id,
                embedding=[1.0] + [0.0] * 1023,
            )
        )
        await db.flush()
        stemmed = await db.scalar(
            text("SELECT count(*) FROM chunks WHERE tsv @@ websearch_to_tsquery('english', :q)"),
            {"q": "requesting holiday"},
        )
        nearest = await db.scalar(
            select(ChunkEmbeddingBgeM3.chunk_id).order_by(
                ChunkEmbeddingBgeM3.embedding.cosine_distance([1.0] + [0.0] * 1023)
            )
        )
    assert stemmed == 1
    assert nearest == chunk.id
    async with tenant_session(roles.app_sessions, globex.tenant_id) as db:
        assert list(await db.scalars(select(ChunkEmbeddingBgeM3.chunk_id))) == []
