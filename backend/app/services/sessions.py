"""Server-side sessions. The cookie holds an opaque token; only its digest is stored."""

import uuid
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.context import RequestContext
from app.domain.principals import subject_principals
from app.models.identity import (
    GroupMember,
    Permission,
    Role,
    RolePermission,
    Tenant,
    TenantQuota,
    User,
    UserRole,
    UserSession,
)
from app.models.platform import TenantSetting
from app.security import tokens
from app.services.audit import Client

PENDING_MINUTES = 10
DEFAULT_MFA_ROLES = ("tenant_admin", "platform_admin")


def now() -> datetime:
    return datetime.now(UTC)


async def role_names(db: AsyncSession, user_id: UUID) -> set[str]:
    query = select(Role.name).join(UserRole, UserRole.role_id == Role.id)
    return set(await db.scalars(query.where(UserRole.user_id == user_id)))


async def required_mfa_state(db: AsyncSession, user: User) -> str:
    """What a freshly authenticated user still has to do."""
    if user.mfa_enabled:
        return "verify"
    configured = await db.scalar(
        select(TenantSetting.value).where(TenantSetting.key == "mfa_required_roles")
    )
    required = set(configured["roles"]) if configured else set(DEFAULT_MFA_ROLES)
    # Platform administrators always need MFA, whatever the tenant configures.
    required.add("platform_admin")
    return "enroll" if required & await role_names(db, user.id) else "ok"


def create(
    db: AsyncSession,
    settings: Settings,
    user: User,
    client: Client,
    mfa_state: str,
    expires_at: datetime | None = None,
) -> str:
    """Add a new session and return its token. Every privilege change gets a new token."""
    token = tokens.new_token(user.tenant_id)
    if expires_at is None:
        lifetime = (
            timedelta(hours=settings.session_absolute_hours)
            if mfa_state == "ok"
            else timedelta(minutes=PENDING_MINUTES)
        )
        expires_at = now() + lifetime
    db.add(
        UserSession(
            tenant_id=user.tenant_id,
            user_id=user.id,
            refresh_token_hash=tokens.digest(token),
            user_agent=client.user_agent,
            ip=client.ip,
            last_seen_at=now(),
            expires_at=expires_at,
            mfa_state=mfa_state,
        )
    )
    return token


async def revoke(db: AsyncSession, session_id: UUID) -> None:
    await db.execute(
        update(UserSession)
        .where(UserSession.id == session_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now())
    )


async def revoke_all(db: AsyncSession, user_id: UUID) -> None:
    await db.execute(
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now())
    )


async def load(
    db: AsyncSession, settings: Settings, token: str, request_id: str
) -> RequestContext | None:
    """Resolve a session token inside a transaction already bound to its tenant."""
    session = await db.scalar(
        select(UserSession).where(UserSession.refresh_token_hash == tokens.digest(token))
    )
    moment = now()
    if (
        session is None
        or session.revoked_at is not None
        or session.expires_at <= moment
        or session.last_seen_at <= moment - timedelta(minutes=settings.session_idle_minutes)
    ):
        return None
    user = await db.get(User, session.user_id)
    tenant = await db.get(Tenant, session.tenant_id)
    if (
        user is None
        or user.status != "active"
        or user.deleted_at is not None
        or tenant is None
        or tenant.status != "active"
    ):
        return None
    if moment - session.last_seen_at > timedelta(minutes=1):
        session.last_seen_at = moment

    return await context_for(
        db,
        user,
        request_id=request_id,
        session_id=session.id,
        mfa_state=session.mfa_state,
    )


async def context_for(
    db: AsyncSession, user: User, *, request_id: str, session_id: uuid.UUID, mfa_state: str
) -> RequestContext:
    """What this user may do right now."""
    # Roles and permissions are read on every request, so changes apply immediately.
    roles = (
        await db.execute(
            select(Role.id, Role.name)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(UserRole.user_id == user.id)
        )
    ).all()
    role_ids = [role_id for role_id, _ in roles]
    permissions = await db.scalars(
        select(Permission.code)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .where(RolePermission.role_id.in_(role_ids))
    )
    groups = await db.scalars(select(GroupMember.group_id).where(GroupMember.user_id == user.id))
    quota = await db.get(TenantQuota, user.tenant_id)
    return RequestContext(
        tenant_requests_per_minute=quota.requests_per_minute if quota else None,
        tenant_id=user.tenant_id,
        user_id=user.id,
        clearance=user.clearance_level,
        department_id=user.department_id,
        principals=subject_principals(user.id, user.department_id, groups, role_ids),
        request_id=request_id,
        session_id=session_id,
        mfa_state=mfa_state,
        email=user.email,
        display_name=user.display_name,
        locale=user.locale,
        roles=frozenset(name for _, name in roles),
        permissions=frozenset(permissions),
    )
