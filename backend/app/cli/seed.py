"""Demo tenants, departments, groups and users. Safe to run repeatedly.

Every demo user gets the password in EAP_SEED_PASSWORD (development only).
"""

import asyncio
import os

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.db.settings import DbAdminSettings
from app.models.identity import (
    Department,
    Group,
    GroupMember,
    Role,
    Tenant,
    TenantQuota,
    User,
    UserRole,
)
from app.security import passwords

TENANTS = (("acme", "Acme"), ("globex", "Globex"), ("initech", "Initech"))
DEPARTMENTS = (
    ("HR", "Human Resources"),
    ("FIN", "Finance"),
    ("ENG", "Engineering"),
    ("LEG", "Legal"),
    ("SAL", "Sales"),
)
# (mailbox, display name, department, clearance, role)
USERS = (
    ("admin", "Tenant Admin", "ENG", 3, "tenant_admin"),
    ("hr.manager", "HR Manager", "HR", 3, "department_manager"),
    ("hr.employee", "HR Employee", "HR", 1, "employee"),
    ("finance.analyst", "Finance Analyst", "FIN", 2, "employee"),
    ("engineer", "Engineer", "ENG", 1, "employee"),
    ("knowledge", "Knowledge Manager", "LEG", 2, "knowledge_manager"),
    ("auditor", "Auditor", "LEG", 2, "auditor"),
)


async def seed(sessions: async_sessionmaker[AsyncSession]) -> int:
    """Create missing demo tenants. Returns how many were created."""
    created = 0
    async with sessions() as db, db.begin():
        rows = await db.execute(select(Role).where(Role.tenant_id.is_(None)))
        roles = {role.name: role.id for role in rows.scalars()}
        for slug, name in TENANTS:
            if await db.scalar(select(Tenant.id).where(Tenant.slug == slug)):
                continue
            tenant = Tenant(slug=slug, name=name)
            db.add(tenant)
            await db.flush()
            db.add(TenantQuota(tenant_id=tenant.id, requests_per_minute=600))

            departments = {
                code: Department(tenant_id=tenant.id, code=code, name=label)
                for code, label in DEPARTMENTS
            }
            db.add_all(departments.values())
            await db.flush()

            managers = Group(tenant_id=tenant.id, name="Managers")
            db.add(managers)
            for mailbox, display, code, clearance, role in USERS:
                user = User(
                    tenant_id=tenant.id,
                    email=f"{mailbox}@{slug}.example",
                    display_name=f"{name} {display}",
                    status="active",
                    department_id=departments[code].id,
                    clearance_level=clearance,
                )
                db.add(user)
                await db.flush()
                db.add(UserRole(tenant_id=tenant.id, user_id=user.id, role_id=roles[role]))
                if role == "department_manager":
                    db.add(GroupMember(tenant_id=tenant.id, group_id=managers.id, user_id=user.id))
            created += 1
    return created


async def set_passwords(sessions: async_sessionmaker[AsyncSession], password: str) -> None:
    """Give demo users without a password the demo password."""
    hashed = await passwords.hash_password(password)
    demo = select(Tenant.id).where(Tenant.slug.in_([slug for slug, _ in TENANTS]))
    async with sessions() as db, db.begin():
        await db.execute(
            update(User)
            .where(User.tenant_id.in_(demo), User.password_hash.is_(None))
            .values(password_hash=hashed, status="active")
        )


async def add_platform_admin(sessions: async_sessionmaker[AsyncSession]) -> None:
    """One platform administrator, in the first demo tenant."""
    email = f"platform@{TENANTS[0][0]}.example"
    async with sessions() as db, db.begin():
        tenant_id = await db.scalar(select(Tenant.id).where(Tenant.slug == TENANTS[0][0]))
        if tenant_id is None or await db.scalar(select(User.id).where(User.email == email)):
            return
        user = User(
            tenant_id=tenant_id,
            email=email,
            display_name="Platform Admin",
            status="active",
            clearance_level=3,
        )
        db.add(user)
        await db.flush()
        role = await db.scalar(
            select(Role.id).where(Role.name == "platform_admin", Role.tenant_id.is_(None))
        )
        db.add(UserRole(tenant_id=tenant_id, user_id=user.id, role_id=role))


async def main() -> None:
    password = os.environ.get("EAP_SEED_PASSWORD", "")
    if get_settings().environment in ("staging", "prod"):
        raise SystemExit("Demo data must not be seeded outside development")
    # Creating tenants is a platform operation, so this uses the platform role.
    engine = create_async_engine(DbAdminSettings().platform_database_url.get_secret_value())
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        created = await seed(sessions)
        await add_platform_admin(sessions)
        if password:
            await set_passwords(sessions, password)
    finally:
        await engine.dispose()
    print(f"seed complete: {created} tenant(s) created")


if __name__ == "__main__":
    asyncio.run(main())
