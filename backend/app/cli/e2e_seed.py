"""A throwaway tenant for the browser tests: `python -m app.cli.e2e_seed <slug>`.

The tests enrol MFA and change data, so they never touch the demo tenants. Needs the same
environment as the demo seed.
"""

import asyncio
import os
import sys

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.db.settings import DbAdminSettings
from app.models.identity import Department, Role, Tenant, TenantQuota, User, UserRole
from app.security import passwords

USERS = (("admin", "tenant_admin", 3), ("knowledge", "knowledge_manager", 2),
         ("employee", "employee", 1))  # fmt: skip


async def main(slug: str) -> None:
    password = os.environ.get("EAP_SEED_PASSWORD", "")
    if get_settings().environment in ("staging", "prod") or not password:
        raise SystemExit("Test data is for development only and needs EAP_SEED_PASSWORD")
    if not slug.startswith("e2e-"):
        raise SystemExit("The tenant name must start with e2e-")
    engine = create_async_engine(DbAdminSettings().platform_database_url.get_secret_value())
    hashed = await passwords.hash_password(password)
    async with async_sessionmaker(engine)() as db, db.begin():
        tenant = Tenant(slug=slug, name="Browser tests")
        db.add(tenant)
        await db.flush()
        db.add(TenantQuota(tenant_id=tenant.id, requests_per_minute=600))
        department = Department(tenant_id=tenant.id, code="GEN", name="General")
        db.add(department)
        await db.flush()
        for mailbox, role, clearance in USERS:
            user = User(
                tenant_id=tenant.id,
                email=f"{mailbox}@{slug}.example",
                display_name=f"E2E {mailbox}",
                status="active",
                password_hash=hashed,
                department_id=department.id,
                clearance_level=clearance,
            )
            db.add(user)
            await db.flush()
            role_id = await db.scalar(
                select(Role.id).where(Role.name == role, Role.tenant_id.is_(None))
            )
            db.add(UserRole(tenant_id=tenant.id, user_id=user.id, role_id=role_id))
    await engine.dispose()
    print(f"created tenant {slug}")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
