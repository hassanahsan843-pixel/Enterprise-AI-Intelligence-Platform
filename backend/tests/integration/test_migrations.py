from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.conftest import Database, Roles, alembic_config, create_database


def test_upgrade_downgrade_upgrade() -> None:
    database = create_database("eap_migrations")
    config = alembic_config(database)
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    command.upgrade(config, "head")


def test_models_match_migrations(database: Database) -> None:
    command.check(alembic_config(database))  # raises if autogenerate would change anything


async def test_every_table_is_protected(roles: Roles) -> None:
    """A new table without row-level security must fail the build."""
    query = text(
        """
        SELECT c.relname, c.relrowsecurity,
               EXISTS (SELECT 1 FROM information_schema.columns col
                       WHERE col.table_name = c.relname AND col.column_name = 'tenant_id')
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
        """
    )
    async with roles.owner.connect() as conn:
        tables = (await conn.execute(query)).all()
        forced = set(
            await conn.scalars(text("SELECT relname FROM pg_class WHERE relforcerowsecurity"))
        )
    without_rls = {name for name, rls, _ in tables if not rls}
    assert without_rls == {"alembic_version", "model_providers", "permissions", "system_settings"}
    partitions = {n for n, _, _ in tables if n.startswith(("audit_logs_", "usage_records_"))}
    unforced = {name for name, _, tenant in tables if tenant} - forced - partitions
    assert unforced == set()


async def test_app_role_is_restricted(database: Database) -> None:
    engine = create_async_engine(database.app)
    async with engine.connect() as conn:
        flags = (
            await conn.execute(
                text(
                    "SELECT rolsuper, rolbypassrls, rolcreatedb, rolcreaterole "
                    "FROM pg_roles WHERE rolname = current_user"
                )
            )
        ).one()
    await engine.dispose()
    assert tuple(flags) == (False, False, False, False)
