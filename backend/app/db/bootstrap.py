"""Create extensions and database roles. Needs superuser. Safe to run repeatedly.

eap_owner          owns the schema and runs migrations
eap_app            API and workers; subject to row-level security, no DDL
eap_platform_admin cross-tenant platform jobs; bypasses row-level security
"""

import asyncio

import asyncpg

from app.db.settings import DbAdminSettings

EXTENSIONS = ("vector", "citext", "pg_trgm")


async def bootstrap(dsn: str, settings: DbAdminSettings) -> None:
    roles = (
        ("eap_owner", settings.db_owner_password, "NOBYPASSRLS"),
        ("eap_app", settings.db_app_password, "NOBYPASSRLS"),
        ("eap_platform_admin", settings.db_platform_password, "BYPASSRLS"),
    )
    conn = await asyncpg.connect(dsn)
    try:
        async with conn.transaction():
            for name in EXTENSIONS:
                await conn.execute(f"CREATE EXTENSION IF NOT EXISTS {name}")
            for role, password, rls in roles:
                if not await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", role):
                    await conn.execute(f"CREATE ROLE {role}")
                # DDL cannot take bind parameters, so the server quotes the password.
                literal = await conn.fetchval(
                    "SELECT quote_literal($1)", password.get_secret_value()
                )
                await conn.execute(
                    f"ALTER ROLE {role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                    f"{rls} PASSWORD {literal}"
                )
            await conn.execute("ALTER SCHEMA public OWNER TO eap_owner")
    finally:
        await conn.close()


async def main() -> None:
    settings = DbAdminSettings()
    await bootstrap(settings.bootstrap_database_url.get_secret_value(), settings)
    print("database roles and extensions are ready")


if __name__ == "__main__":
    asyncio.run(main())
