"""A throwaway tenant for load tests: `python -m app.cli.load_seed load-<name> --users 100`.

Every virtual user gets their own account, so per-user rate limits behave as they would for
real people. One knowledge manager (`knowledge@<slug>.example`) uploads the test documents.
Development only; needs EAP_SEED_PASSWORD.
"""

import argparse
import asyncio
import os

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.db.settings import DbAdminSettings
from app.models.identity import Department, Role, Tenant, TenantQuota, User, UserRole
from app.security import passwords


async def main(slug: str, users: int) -> None:
    password = os.environ.get("EAP_SEED_PASSWORD", "")
    if get_settings().environment in ("staging", "prod") or not password:
        raise SystemExit("Test data is for development only and needs EAP_SEED_PASSWORD")
    if not slug.startswith("load-"):
        raise SystemExit("The tenant name must start with load-")
    engine = create_async_engine(DbAdminSettings().platform_database_url.get_secret_value())
    hashed = await passwords.hash_password(password)
    async with async_sessionmaker(engine)() as db, db.begin():
        tenant = Tenant(slug=slug, name="Load test")
        db.add(tenant)
        await db.flush()
        db.add(TenantQuota(tenant_id=tenant.id))  # no tenant-wide limit: users have their own
        department = Department(tenant_id=tenant.id, code="GEN", name="General")
        db.add(department)
        await db.flush()
        roles = {
            r.name: r.id for r in await db.scalars(select(Role).where(Role.tenant_id.is_(None)))
        }
        accounts = [("knowledge", "knowledge_manager")]
        accounts += [(f"user{n:03}", "employee") for n in range(users)]
        for mailbox, role in accounts:
            user = User(
                tenant_id=tenant.id,
                email=f"{mailbox}@{slug}.example",
                display_name=mailbox,
                status="active",
                password_hash=hashed,
                department_id=department.id,
                clearance_level=1,
            )
            db.add(user)
            await db.flush()
            db.add(UserRole(tenant_id=tenant.id, user_id=user.id, role_id=roles[role]))
    await engine.dispose()
    print(f"created tenant {slug} with {users} users")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("slug")
    parser.add_argument("--users", type=int, default=100)
    args = parser.parse_args()
    asyncio.run(main(args.slug, args.users))
