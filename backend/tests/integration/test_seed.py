from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.cli.seed import TENANTS, USERS, add_platform_admin, seed, set_passwords
from tests.integration.conftest import Roles


async def test_seed_is_idempotent(roles: Roles) -> None:
    sessions = async_sessionmaker(roles.platform, expire_on_commit=False)
    assert await seed(sessions) == len(TENANTS)
    assert await seed(sessions) == 0
    async with roles.platform.connect() as conn:
        users = await conn.scalar(text("SELECT count(*) FROM users WHERE email LIKE '%@acme.%'"))
        assigned = await conn.scalar(
            text(
                "SELECT count(*) FROM user_roles ur JOIN users u ON u.id = ur.user_id "
                "WHERE u.email LIKE '%@acme.%'"
            )
        )
    assert users == assigned == len(USERS)

    await add_platform_admin(sessions)
    await add_platform_admin(sessions)
    await set_passwords(sessions, "demo-password-123")
    async with roles.platform.connect() as conn:
        without = await conn.scalar(
            text("SELECT count(*) FROM users WHERE email LIKE '%@acme.%' AND password_hash IS NULL")
        )
        total = await conn.scalar(text("SELECT count(*) FROM users WHERE email LIKE '%@acme.%'"))
    assert (without, total) == (0, len(USERS) + 1)
