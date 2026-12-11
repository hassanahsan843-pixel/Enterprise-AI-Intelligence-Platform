"""Organization administration. Rows of other tenants are invisible, so they are 404."""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from sqlalchemy import Select, delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from uuid6 import uuid7

from app.api.deps import current, resources, transaction
from app.api.v1.common import Cursor, Limit
from app.domain import policy
from app.domain.authorization import (
    NotAllowed,
    check_may_grant,
    check_may_modify_user,
    check_role_permissions,
)
from app.models.base import Base
from app.models.identity import (
    AccessPolicy,
    Department,
    Group,
    GroupMember,
    Permission,
    Role,
    RolePermission,
    TenantQuota,
    User,
    UserRole,
)
from app.models.platform import TenantSetting
from app.schemas.common import Page
from app.schemas.identity import (
    DepartmentOut,
    DepartmentWrite,
    GroupOut,
    GroupWrite,
    PolicyOut,
    PolicyWrite,
    QuotaOut,
    QuotaUpdate,
    RoleOut,
    RoleWrite,
    SettingsOut,
    SettingsUpdate,
    TenantOut,
    TenantWrite,
    UserCreate,
    UserOut,
    UserUpdate,
)
from app.services import audit, auth, sessions

router = APIRouter()


@asynccontextmanager
async def _admin(request: Request) -> AsyncIterator[AsyncSession]:
    """Tenant transaction that turns refused or conflicting changes into 403 and 409."""
    try:
        async with transaction(request) as db:
            yield db
    except NotAllowed as exc:
        raise HTTPException(403, str(exc)) from exc
    except IntegrityError as exc:
        raise HTTPException(409, "Conflicts with existing data") from exc


def _audit(
    db: AsyncSession,
    request: Request,
    action: str,
    resource_type: str,
    resource_id: object = None,
    meta: dict[str, Any] | None = None,
) -> None:
    ctx = current(request)
    audit.record(
        db,
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        client=audit.client_of(request),
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        meta=meta,
    )


async def _get[T: Base](db: AsyncSession, model: type[T], identifier: UUID) -> T:
    # A query rather than db.get(): the identity map must not bypass row-level security.
    key: Any = model.__table__.c.id
    found = await db.scalar(select(model).where(key == identifier))
    if found is None:
        raise HTTPException(404, f"{model.__name__} not found")
    return found


async def _page(
    db: AsyncSession, query: Select[Any], column: Any, cursor: str | None, limit: int
) -> tuple[Sequence[Any], str | None]:
    if cursor:
        try:
            query = query.where(column > UUID(cursor))
        except ValueError as exc:
            raise HTTPException(422, "Invalid cursor") from exc
    rows = (await db.scalars(query.order_by(column).limit(limit + 1))).all()
    return rows[:limit], str(rows[limit - 1].id) if len(rows) > limit else None


async def _require_all(db: AsyncSession, model: Any, ids: set[UUID], label: str) -> None:
    """Every referenced row must be visible to this tenant."""
    found = await db.scalar(select(func.count()).select_from(model).where(model.id.in_(ids)))
    if found != len(ids):
        raise HTTPException(422, f"Unknown {label}")


# --- users ---------------------------------------------------------------------------


async def _role_facts(db: AsyncSession, role_ids: set[UUID]) -> tuple[set[str], set[str]]:
    """(role names, permissions) of the given roles."""
    names = await db.scalars(select(Role.name).where(Role.id.in_(role_ids)))
    permissions = await db.scalars(
        select(Permission.code)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .where(RolePermission.role_id.in_(role_ids))
    )
    return set(names), set(permissions)


def _check_permissions_within(request: Request, permissions: set[str]) -> None:
    ctx = current(request)
    # Tenant administrators appoint auditors without being able to read content themselves.
    if "tenant_admin" in ctx.roles:
        permissions = permissions - {"audit.view_content"}
    check_role_permissions(ctx, permissions)


async def _check_roles(db: AsyncSession, request: Request, role_ids: set[UUID]) -> None:
    await _require_all(db, Role, role_ids, "role")
    names, permissions = await _role_facts(db, role_ids)
    check_may_grant(current(request), names, None)
    _check_permissions_within(request, permissions)


async def _check_target(db: AsyncSession, request: Request, user: User) -> None:
    """Nobody may change an account that is more privileged than their own."""
    ctx = current(request)
    held = set(await db.scalars(select(UserRole.role_id).where(UserRole.user_id == user.id)))
    names, permissions = await _role_facts(db, held)
    check_may_modify_user(ctx, names, is_self=False)
    _check_permissions_within(request, permissions)
    check_may_grant(ctx, set(), user.clearance_level)


async def _live_user(db: AsyncSession, user_id: UUID) -> User:
    user = await _get(db, User, user_id)
    if user.deleted_at is not None:
        raise HTTPException(404, "User not found")
    return user


@router.get("/admin/users")
async def list_users(request: Request, cursor: Cursor = None, limit: Limit = 50) -> Page[UserOut]:
    async with _admin(request) as db:
        query = select(User).where(User.deleted_at.is_(None))
        rows, after = await _page(db, query, User.id, cursor, limit)
        return Page(items=[UserOut.model_validate(r) for r in rows], next_cursor=after)


@router.post("/admin/users", status_code=201)
async def create_user(body: UserCreate, request: Request, tasks: BackgroundTasks) -> UserOut:
    ctx = current(request)
    async with _admin(request) as db:
        role_ids = set(body.role_ids) or set(
            await db.scalars(
                select(Role.id).where(Role.name == "employee", Role.tenant_id.is_(None))
            )
        )
        check_may_grant(ctx, set(), body.clearance_level)
        await _check_roles(db, request, role_ids)
        if body.department_id:
            await _require_all(db, Department, {body.department_id}, "department")
        quota = await db.get(TenantQuota, ctx.tenant_id)
        if quota and quota.max_users is not None:
            count = await db.scalar(
                select(func.count()).select_from(User).where(User.deleted_at.is_(None))
            )
            if (count or 0) >= quota.max_users:
                raise HTTPException(409, "User quota reached")
        user = User(
            tenant_id=ctx.tenant_id,
            email=body.email,
            display_name=body.display_name,
            status="invited",
            department_id=body.department_id,
            clearance_level=body.clearance_level,
        )
        db.add(user)
        await db.flush()
        db.add_all(UserRole(tenant_id=ctx.tenant_id, user_id=user.id, role_id=r) for r in role_ids)
        _audit(
            db,
            request,
            "user.create",
            "user",
            user.id,
            {"roles": sorted(str(r) for r in role_ids), "clearance": body.clearance_level},
        )
        await db.refresh(user)
        result = UserOut.model_validate(user)
    tasks.add_task(
        auth.send_reset_link,
        resources(request),
        ctx.tenant_id,
        result.id,
        audit.client_of(request),
        invite=True,
    )
    return result


@router.get("/admin/users/{user_id}")
async def get_user(user_id: UUID, request: Request) -> UserOut:
    async with _admin(request) as db:
        return UserOut.model_validate(await _live_user(db, user_id))


@router.patch("/admin/users/{user_id}")
async def update_user(user_id: UUID, body: UserUpdate, request: Request) -> UserOut:
    ctx = current(request)
    changes = body.model_dump(exclude_unset=True)
    async with _admin(request) as db:
        user = await _live_user(db, user_id)
        if user_id == ctx.user_id:
            if set(changes) - {"display_name"}:
                check_may_modify_user(ctx, set(), is_self=True)
        else:
            await _check_target(db, request, user)
        check_may_grant(ctx, set(), changes.get("clearance_level"))
        role_ids = changes.pop("role_ids", None)
        if role_ids is not None:
            await _check_roles(db, request, set(role_ids))
            await db.execute(delete(UserRole).where(UserRole.user_id == user.id))
            db.add_all(
                UserRole(tenant_id=ctx.tenant_id, user_id=user.id, role_id=r) for r in set(role_ids)
            )
        if changes.get("department_id"):
            await _require_all(db, Department, {changes["department_id"]}, "department")
        for field, value in changes.items():
            # department_id may be cleared; the other columns are not nullable.
            if value is not None or field == "department_id":
                setattr(user, field, value)
        if changes.get("status") == "disabled":
            await sessions.revoke_all(db, user.id)
        meta = body.model_dump(mode="json", exclude_unset=True, exclude={"display_name"})
        _audit(db, request, "user.update", "user", user.id, meta)
        await db.flush()
        await db.refresh(user)
        return UserOut.model_validate(user)


@router.delete("/admin/users/{user_id}", status_code=204, response_model=None)
async def delete_user(user_id: UUID, request: Request) -> None:
    async with _admin(request) as db:
        user = await _live_user(db, user_id)
        if user_id == current(request).user_id:
            raise HTTPException(403, "You cannot delete your own account")
        await _check_target(db, request, user)
        user.deleted_at = sessions.now()
        user.status = "disabled"
        await sessions.revoke_all(db, user.id)
        _audit(db, request, "user.delete", "user", user.id)


@router.delete("/admin/users/{user_id}/sessions", status_code=204, response_model=None)
async def revoke_user_sessions(user_id: UUID, request: Request) -> None:
    async with _admin(request) as db:
        user = await _live_user(db, user_id)
        if user_id != current(request).user_id:
            await _check_target(db, request, user)
        await sessions.revoke_all(db, user.id)
        _audit(db, request, "user.sessions.revoke", "user", user.id)


# --- roles ---------------------------------------------------------------------------


async def _role_out(db: AsyncSession, role: Role) -> RoleOut:
    _, permissions = await _role_facts(db, {role.id})
    return RoleOut(
        id=role.id,
        created_at=role.created_at,
        name=role.name,
        description=role.description,
        system=role.tenant_id is None,
        permissions=sorted(permissions),
    )


async def _own_role(db: AsyncSession, role_id: UUID) -> Role:
    role = await _get(db, Role, role_id)
    if role.tenant_id is None:
        raise HTTPException(403, "System roles cannot be changed")
    return role


async def _set_permissions(db: AsyncSession, request: Request, role: Role, codes: set[str]) -> None:
    rows = (
        await db.execute(select(Permission.id, Permission.code).where(Permission.code.in_(codes)))
    ).all()
    if len(rows) != len(codes):
        raise HTTPException(422, "Unknown permission")
    check_role_permissions(current(request), codes)
    await db.execute(delete(RolePermission).where(RolePermission.role_id == role.id))
    db.add_all(
        RolePermission(tenant_id=role.tenant_id, role_id=role.id, permission_id=permission_id)
        for permission_id, _ in rows
    )
    await db.flush()


@router.get("/admin/roles")
async def list_roles(request: Request, cursor: Cursor = None, limit: Limit = 50) -> Page[RoleOut]:
    async with _admin(request) as db:
        rows, after = await _page(db, select(Role), Role.id, cursor, limit)
        return Page(items=[await _role_out(db, r) for r in rows], next_cursor=after)


@router.post("/admin/roles", status_code=201)
async def create_role(body: RoleWrite, request: Request) -> RoleOut:
    ctx = current(request)
    async with _admin(request) as db:
        if await db.scalar(select(Role.id).where(Role.name == body.name, Role.tenant_id.is_(None))):
            raise HTTPException(409, "This name belongs to a system role")
        role = Role(tenant_id=ctx.tenant_id, name=body.name, description=body.description)
        db.add(role)
        await db.flush()
        await _set_permissions(db, request, role, set(body.permissions))
        _audit(db, request, "role.create", "role", role.id, {"permissions": body.permissions})
        await db.refresh(role)
        return await _role_out(db, role)


@router.get("/admin/roles/{role_id}")
async def get_role(role_id: UUID, request: Request) -> RoleOut:
    async with _admin(request) as db:
        return await _role_out(db, await _get(db, Role, role_id))


@router.patch("/admin/roles/{role_id}")
async def update_role(role_id: UUID, body: RoleWrite, request: Request) -> RoleOut:
    async with _admin(request) as db:
        role = await _own_role(db, role_id)
        if await db.scalar(select(Role.id).where(Role.name == body.name, Role.tenant_id.is_(None))):
            raise HTTPException(409, "This name belongs to a system role")
        role.name, role.description = body.name, body.description
        await _set_permissions(db, request, role, set(body.permissions))
        _audit(db, request, "role.update", "role", role.id, {"permissions": body.permissions})
        await db.flush()
        await db.refresh(role)
        return await _role_out(db, role)


@router.delete("/admin/roles/{role_id}", status_code=204, response_model=None)
async def delete_role(role_id: UUID, request: Request) -> None:
    async with _admin(request) as db:
        role = await _own_role(db, role_id)
        await db.delete(role)
        _audit(db, request, "role.delete", "role", role_id)


# --- departments ---------------------------------------------------------------------


async def _check_parent(db: AsyncSession, department_id: UUID | None, parent: UUID | None) -> None:
    seen = {department_id}
    while parent is not None:
        if parent in seen:
            raise HTTPException(422, "A department cannot be inside itself")
        seen.add(parent)
        row = await db.scalar(select(Department).where(Department.id == parent))
        if row is None:
            raise HTTPException(422, "Unknown department")
        parent = row.parent_id


@router.get("/admin/departments")
async def list_departments(
    request: Request, cursor: Cursor = None, limit: Limit = 50
) -> Page[DepartmentOut]:
    async with _admin(request) as db:
        rows, after = await _page(db, select(Department), Department.id, cursor, limit)
        return Page(items=[DepartmentOut.model_validate(r) for r in rows], next_cursor=after)


@router.post("/admin/departments", status_code=201)
async def create_department(body: DepartmentWrite, request: Request) -> DepartmentOut:
    async with _admin(request) as db:
        await _check_parent(db, None, body.parent_id)
        row = Department(tenant_id=current(request).tenant_id, **body.model_dump())
        db.add(row)
        await db.flush()
        _audit(db, request, "department.create", "department", row.id)
        await db.refresh(row)
        return DepartmentOut.model_validate(row)


@router.get("/admin/departments/{department_id}")
async def get_department(department_id: UUID, request: Request) -> DepartmentOut:
    async with _admin(request) as db:
        return DepartmentOut.model_validate(await _get(db, Department, department_id))


@router.patch("/admin/departments/{department_id}")
async def update_department(
    department_id: UUID, body: DepartmentWrite, request: Request
) -> DepartmentOut:
    async with _admin(request) as db:
        row = await _get(db, Department, department_id)
        await _check_parent(db, department_id, body.parent_id)
        row.name, row.code, row.parent_id = body.name, body.code, body.parent_id
        _audit(db, request, "department.update", "department", row.id)
        await db.flush()
        await db.refresh(row)
        return DepartmentOut.model_validate(row)


@router.delete("/admin/departments/{department_id}", status_code=204, response_model=None)
async def delete_department(department_id: UUID, request: Request) -> None:
    async with _admin(request) as db:
        await db.delete(await _get(db, Department, department_id))
        _audit(db, request, "department.delete", "department", department_id)


# --- groups --------------------------------------------------------------------------


async def _set_members(db: AsyncSession, request: Request, group: Group, ids: set[UUID]) -> None:
    await _require_all(db, User, ids, "user")
    await db.execute(delete(GroupMember).where(GroupMember.group_id == group.id))
    tenant_id = current(request).tenant_id
    db.add_all(GroupMember(tenant_id=tenant_id, group_id=group.id, user_id=u) for u in ids)


@router.get("/admin/groups")
async def list_groups(request: Request, cursor: Cursor = None, limit: Limit = 50) -> Page[GroupOut]:
    async with _admin(request) as db:
        rows, after = await _page(db, select(Group), Group.id, cursor, limit)
        return Page(items=[GroupOut.model_validate(r) for r in rows], next_cursor=after)


@router.post("/admin/groups", status_code=201)
async def create_group(body: GroupWrite, request: Request) -> GroupOut:
    async with _admin(request) as db:
        group = Group(tenant_id=current(request).tenant_id, name=body.name)
        db.add(group)
        await db.flush()
        await _set_members(db, request, group, set(body.member_ids))
        meta = {"members": sorted(str(m) for m in body.member_ids)}
        _audit(db, request, "group.create", "group", group.id, meta)
        await db.refresh(group)
        return GroupOut.model_validate(group)


@router.get("/admin/groups/{group_id}")
async def get_group(group_id: UUID, request: Request) -> GroupOut:
    async with _admin(request) as db:
        return GroupOut.model_validate(await _get(db, Group, group_id))


@router.patch("/admin/groups/{group_id}")
async def update_group(group_id: UUID, body: GroupWrite, request: Request) -> GroupOut:
    async with _admin(request) as db:
        group = await _get(db, Group, group_id)
        group.name = body.name
        meta = None
        if "member_ids" in body.model_fields_set:
            await _set_members(db, request, group, set(body.member_ids))
            meta = {"members": sorted(str(m) for m in body.member_ids)}
        _audit(db, request, "group.update", "group", group.id, meta)
        await db.flush()
        await db.refresh(group)
        return GroupOut.model_validate(group)


@router.delete("/admin/groups/{group_id}", status_code=204, response_model=None)
async def delete_group(group_id: UUID, request: Request) -> None:
    async with _admin(request) as db:
        await db.delete(await _get(db, Group, group_id))
        _audit(db, request, "group.delete", "group", group_id)


# --- access policies -----------------------------------------------------------------


def _check_condition(condition: dict[str, Any]) -> None:
    try:
        policy.parse(condition)
    except policy.InvalidPolicy as exc:
        raise HTTPException(422, f"Invalid condition: {exc}") from exc


@router.get("/admin/policies")
async def list_policies(
    request: Request, cursor: Cursor = None, limit: Limit = 50
) -> Page[PolicyOut]:
    async with _admin(request) as db:
        rows, after = await _page(db, select(AccessPolicy), AccessPolicy.id, cursor, limit)
        return Page(items=[PolicyOut.model_validate(r) for r in rows], next_cursor=after)


@router.post("/admin/policies", status_code=201)
async def create_policy(body: PolicyWrite, request: Request) -> PolicyOut:
    _check_condition(body.condition)
    async with _admin(request) as db:
        row = AccessPolicy(tenant_id=current(request).tenant_id, **body.model_dump())
        db.add(row)
        await db.flush()
        _audit(db, request, "policy.create", "policy", row.id, body.model_dump(mode="json"))
        await db.refresh(row)
        return PolicyOut.model_validate(row)


@router.get("/admin/policies/{policy_id}")
async def get_policy(policy_id: UUID, request: Request) -> PolicyOut:
    async with _admin(request) as db:
        return PolicyOut.model_validate(await _get(db, AccessPolicy, policy_id))


@router.patch("/admin/policies/{policy_id}")
async def update_policy(policy_id: UUID, body: PolicyWrite, request: Request) -> PolicyOut:
    _check_condition(body.condition)
    async with _admin(request) as db:
        row = await _get(db, AccessPolicy, policy_id)
        for field, value in body.model_dump().items():
            setattr(row, field, value)
        _audit(db, request, "policy.update", "policy", row.id, body.model_dump(mode="json"))
        await db.flush()
        await db.refresh(row)
        return PolicyOut.model_validate(row)


@router.delete("/admin/policies/{policy_id}", status_code=204, response_model=None)
async def delete_policy(policy_id: UUID, request: Request) -> None:
    async with _admin(request) as db:
        await db.delete(await _get(db, AccessPolicy, policy_id))
        _audit(db, request, "policy.delete", "policy", policy_id)


# --- tenants (platform administrators only) ------------------------------------------


def _require_platform_admin(request: Request) -> None:
    if not current(request).is_platform_admin:
        raise HTTPException(403, "Platform administrators only")


async def _tenants(db: AsyncSession) -> list[TenantOut]:
    rows = await db.execute(text("SELECT * FROM platform_list_tenants()"))
    return [TenantOut.model_validate(dict(r)) for r in rows.mappings()]


async def _tenant(db: AsyncSession, tenant_id: UUID) -> TenantOut:
    for tenant in await _tenants(db):
        if tenant.id == tenant_id:
            return tenant
    raise HTTPException(404, "Tenant not found")


async def _save_tenant(
    db: AsyncSession, tenant_id: UUID, slug: str, name: str, status: str
) -> TenantOut:
    rows = await db.execute(
        text("SELECT * FROM platform_save_tenant(:id, :slug, :name, :status)"),
        {"id": tenant_id, "slug": slug, "name": name, "status": status},
    )
    return TenantOut.model_validate(dict(rows.mappings().one()))


@router.get("/admin/tenants")
async def list_tenants(
    request: Request, cursor: Cursor = None, limit: Limit = 50
) -> Page[TenantOut]:
    _require_platform_admin(request)
    async with _admin(request) as db:
        items = [t for t in await _tenants(db) if not cursor or str(t.id) > cursor]
    after = str(items[limit - 1].id) if len(items) > limit else None
    return Page(items=items[:limit], next_cursor=after)


@router.post("/admin/tenants", status_code=201)
async def create_tenant(body: TenantWrite, request: Request) -> TenantOut:
    _require_platform_admin(request)
    async with _admin(request) as db:
        tenant = await _save_tenant(db, uuid7(), body.slug, body.name, body.status)
        _audit(db, request, "tenant.create", "tenant", tenant.id)
        return tenant


@router.get("/admin/tenants/{tenant_id}")
async def get_tenant(tenant_id: UUID, request: Request) -> TenantOut:
    _require_platform_admin(request)
    async with _admin(request) as db:
        return await _tenant(db, tenant_id)


@router.patch("/admin/tenants/{tenant_id}")
async def update_tenant(tenant_id: UUID, body: TenantWrite, request: Request) -> TenantOut:
    _require_platform_admin(request)
    async with _admin(request) as db:
        await _tenant(db, tenant_id)
        tenant = await _save_tenant(db, tenant_id, body.slug, body.name, body.status)
        _audit(db, request, "tenant.update", "tenant", tenant_id, {"status": body.status})
        return tenant


@router.delete("/admin/tenants/{tenant_id}", status_code=204, response_model=None)
async def delete_tenant(tenant_id: UUID, request: Request) -> None:
    """Suspends the tenant. Erasing its data is a separate, deliberate process."""
    _require_platform_admin(request)
    if tenant_id == current(request).tenant_id:
        raise HTTPException(403, "You cannot suspend your own tenant")
    async with _admin(request) as db:
        tenant = await _tenant(db, tenant_id)
        await _save_tenant(db, tenant_id, tenant.slug, tenant.name, "suspended")
        _audit(db, request, "tenant.suspend", "tenant", tenant_id)


# --- settings and quotas -------------------------------------------------------------


@router.get("/admin/settings")
async def get_settings(request: Request) -> SettingsOut:
    async with _admin(request) as db:
        rows = await db.scalars(select(TenantSetting))
        return SettingsOut(values={r.key: r.value for r in rows})


def _check_setting(key: str, value: Any) -> None:
    if key == "mfa_required_roles":
        roles = value.get("roles") if isinstance(value, dict) else None
        if isinstance(roles, list) and roles and all(isinstance(r, str) for r in roles):
            return
        raise HTTPException(422, 'mfa_required_roles must be {"roles": ["name", ...]}')
    if key == "pii_policy":
        actions = value.get("actions") if isinstance(value, dict) else None
        allowed = {"allow", "block_external_llm", "raise_classification"}
        if isinstance(actions, list) and all(a in allowed for a in actions):
            return
        raise HTTPException(422, f'pii_policy must be {{"actions": [...]}} from {sorted(allowed)}')
    if key == "external_llm":
        if isinstance(value, dict) and isinstance(value.get("allowed"), bool):
            return
        raise HTTPException(422, 'external_llm must be {"allowed": true or false}')
    if key == "glossary":
        terms = value.get("terms") if isinstance(value, dict) else None
        if (
            isinstance(terms, dict)
            and len(terms) <= 500
            and all(isinstance(v, str) and 0 < len(v) <= 200 for v in terms.values())
        ):
            return
        raise HTTPException(422, 'glossary must be {"terms": {"PTO": "paid time off", ...}}')
    raise HTTPException(422, f"Unknown setting: {key}")


@router.patch("/admin/settings")
async def update_settings(body: SettingsUpdate, request: Request) -> SettingsOut:
    for key, value in body.values.items():
        _check_setting(key, value)
    ctx = current(request)
    async with _admin(request) as db:
        for key, value in body.values.items():
            row = await db.get(TenantSetting, (ctx.tenant_id, key))
            if row is None:
                db.add(TenantSetting(tenant_id=ctx.tenant_id, key=key, value=value))
            else:
                row.value = value
        _audit(db, request, "settings.update", "settings", None, body.values)
        await db.flush()
        rows = await db.scalars(select(TenantSetting))
        return SettingsOut(values={r.key: r.value for r in rows})


@router.get("/admin/quotas")
async def get_quotas(request: Request) -> QuotaOut:
    async with _admin(request) as db:
        row = await db.get(TenantQuota, current(request).tenant_id)
        if row is None:
            return QuotaOut.model_validate(dict.fromkeys(QuotaOut.model_fields))
        return QuotaOut.model_validate(row)


@router.patch("/admin/quotas")
async def update_quotas(body: QuotaUpdate, request: Request) -> QuotaOut:
    # Quotas limit the tenant, so the tenant must not be able to lift them.
    _require_platform_admin(request)
    ctx = current(request)
    async with _admin(request) as db:
        row = await db.get(TenantQuota, ctx.tenant_id)
        if row is None:
            row = TenantQuota(tenant_id=ctx.tenant_id)
            db.add(row)
        changes = body.model_dump(exclude_unset=True)
        for field, value in changes.items():
            setattr(row, field, value)
        _audit(db, request, "quota.update", "quota", ctx.tenant_id, changes)
        await db.flush()
        return QuotaOut.model_validate(row)
