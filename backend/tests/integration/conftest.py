"""Integration tests run against a real PostgreSQL, in throwaway databases.

Needs the bootstrap (superuser) URL; see EAP_BOOTSTRAP_DATABASE_URL.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import asyncpg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import URL, make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.db.bootstrap import bootstrap
from app.db.settings import DbAdminSettings


@dataclass(frozen=True)
class Database:
    superuser: str
    owner: str
    app: str
    platform: str


def create_database(name: str) -> Database:
    settings = DbAdminSettings()
    base = make_url(settings.bootstrap_database_url.get_secret_value())

    def url(user: str | None = None, password: str | None = None, driver: str = "") -> str:
        target: URL = base.set(database=name, drivername=f"postgresql{driver}")
        if user:
            target = target.set(username=user, password=password)
        return target.render_as_string(hide_password=False)

    async def recreate() -> None:
        conn = await asyncpg.connect(settings.bootstrap_database_url.get_secret_value())
        try:
            await conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
            await conn.execute(f"CREATE DATABASE {name}")
        finally:
            await conn.close()
        await bootstrap(url(), settings)

    asyncio.run(recreate())
    async_url = "+asyncpg"
    return Database(
        superuser=url(driver=async_url),
        owner=url("eap_owner", settings.db_owner_password.get_secret_value(), async_url),
        app=url("eap_app", settings.db_app_password.get_secret_value(), async_url),
        platform=url(
            "eap_platform_admin", settings.db_platform_password.get_secret_value(), async_url
        ),
    )


def alembic_config(database: Database) -> Config:
    config = Config("alembic.ini")
    config.attributes["url"] = database.owner
    return config


@pytest.fixture(scope="session")
def database() -> Database:
    db = create_database("eap_test")
    command.upgrade(alembic_config(db), "head")
    return db


@dataclass
class Roles:
    """One engine per database role. The app pool has a single connection on purpose,
    so tests also cover what the next user of a pooled connection can see."""

    app: AsyncEngine
    platform: AsyncEngine
    owner: AsyncEngine
    superuser: AsyncEngine

    @property
    def app_sessions(self) -> async_sessionmaker[AsyncSession]:
        return async_sessionmaker(self.app, expire_on_commit=False)


@pytest.fixture
async def roles(database: Database) -> AsyncIterator[Roles]:
    engines = Roles(
        app=create_async_engine(database.app, pool_size=1, max_overflow=0),
        platform=create_async_engine(database.platform),
        owner=create_async_engine(database.owner),
        superuser=create_async_engine(database.superuser),
    )
    yield engines
    for engine in (engines.app, engines.platform, engines.owner, engines.superuser):
        await engine.dispose()


@dataclass(frozen=True)
class Org:
    tenant_id: uuid.UUID
    user_id: uuid.UUID
    department_id: uuid.UUID
    custom_role_id: uuid.UUID
    document_id: uuid.UUID


async def _make_org(roles: Roles) -> Org:
    from app.models.documents import Document
    from app.models.identity import Department, Role, Tenant, User

    marker = uuid.uuid4().hex[:8]
    async with async_sessionmaker(roles.platform, expire_on_commit=False)() as db, db.begin():
        tenant = Tenant(slug=f"t-{marker}", name=marker)
        db.add(tenant)
        await db.flush()
        department = Department(tenant_id=tenant.id, name="HR", code="HR")
        db.add(department)
        await db.flush()
        user = User(tenant_id=tenant.id, email=f"u@{marker}.example", display_name="U")
        role = Role(tenant_id=tenant.id, name="custom")
        db.add_all([user, role])
        await db.flush()
        document = Document(
            tenant_id=tenant.id, display_id="DOC-1", title=f"secret {marker}", owner_id=user.id
        )
        db.add(document)
    return Org(tenant.id, user.id, department.id, role.id, document.id)


@pytest.fixture
async def acme(roles: Roles) -> Org:
    return await _make_org(roles)


@pytest.fixture
async def globex(roles: Roles) -> Org:
    return await _make_org(roles)
