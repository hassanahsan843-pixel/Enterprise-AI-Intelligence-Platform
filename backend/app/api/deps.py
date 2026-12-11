"""Authentication and authorization for every /api/v1 request.

One router-level dependency: a route is either listed as public or needs a session, and a
route without a permission rule is refused.
"""

import hmac
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.context import RequestContext
from app.core.db import tenant_session
from app.core.resources import Resources
from app.security import tokens
from app.services import audit, ratelimit, sessions

SESSION_COOKIE = "eap_session"
CSRF_COOKIE = "eap_csrf"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

PUBLIC = [
    ("POST", r"/auth/login"),
    ("POST", r"/auth/password/(forgot|reset)"),
    ("GET", r"/auth/oidc/[^/]+/(login|callback)"),
]
# Reachable while a second factor is still outstanding.
MFA_PENDING = [
    ("POST", r"/auth/mfa/(verify|enroll)"),
    ("POST", r"/auth/logout"),
    ("GET", r"/users/me"),
]
# First match wins. None means any fully signed-in user.
RULES: list[tuple[str, str, str | None]] = [
    ("*", r"/auth/.*", None),
    ("*", r"/users/me(/.*)?", None),
    ("*", r"/admin/(users|tenants)(/.*)?", "users.manage"),
    ("*", r"/admin/roles(/.*)?", "roles.manage"),
    ("*", r"/admin/(departments|groups)(/.*)?", "departments.manage"),
    ("*", r"/admin/(policies|settings|quotas|connectors)(/.*)?", "settings.manage"),
    ("*", r"/admin/models(/.*)?", "models.manage"),
    ("*", r"/admin/analytics(/.*)?", "settings.manage"),
    ("GET", r"/admin/content-health", "documents.manage"),
    ("*", r"/admin/prompts(/.*)?", "prompts.manage"),
    ("*", r"/admin/evaluations(/.*)?", "evaluations.run"),
    ("GET", r"/admin/pipelines(/.*)?", "pipelines.view"),
    ("*", r"/admin/pipelines(/.*)?", "pipelines.manage"),
    ("GET", r"/admin/metrics/cost", "cost.view"),
    ("GET", r"/admin/(metrics/.*|audit-logs|security/events)", "audit.view"),
    ("GET", r"/documents(/.*)?", "documents.read"),
    ("POST", r"/documents", "documents.upload"),
    ("POST", r"/documents/[^/]+/versions", "documents.upload"),
    ("PUT", r"/documents/[^/]+/acl", "documents.acl.manage"),
    ("*", r"/documents/.*", "documents.manage"),
    ("POST", r"/search", "search.use"),
    ("POST", r"/chat/conversations/[^/]+/share", "conversations.share"),
    ("*", r"/(chat|workspaces|saved-prompts|bookmarks)(/.*)?", "chat.use"),
    ("POST", r"/feedback", "chat.use"),
    ("*", r"/exports(/.*)?", "reports.generate"),
    ("GET", r"/workflows/[^/]+/export", "reports.generate"),
    ("*", r"/workflows(/.*)?", "chat.use"),
    ("*", r"/approvals(/.*)?", "workflows.approve"),
]


def is_listed(method: str, path: str, table: list[tuple[str, str]]) -> bool:
    return any(method == m and re.fullmatch(pattern, path) for m, pattern in table)


def permission_for(method: str, path: str) -> str | None:
    """The permission a signed-in user needs. Raises LookupError for unknown paths."""
    for rule_method, pattern, permission in RULES:
        if rule_method in ("*", method) and re.fullmatch(pattern, path):
            return permission
    raise LookupError(path)


def resources(request: Request) -> Resources:
    result: Resources = request.app.state.resources
    return result


def current(request: Request) -> RequestContext:
    ctx: RequestContext | None = getattr(request.state, "ctx", None)
    if ctx is None:
        raise HTTPException(401, "Not signed in")
    return ctx


@asynccontextmanager
async def transaction(request: Request) -> AsyncIterator[AsyncSession]:
    """A transaction bound to the signed-in user's tenant. Commits on a clean exit."""
    ctx = current(request)
    async with tenant_session(resources(request).sessions, ctx.tenant_id, ctx.user_id) as db:
        yield db


async def authorize(request: Request) -> None:
    method, path = request.method, request.url.path.removeprefix("/api/v1")
    if is_listed(method, path, PUBLIC):
        return
    res = resources(request)
    settings: Settings = res.settings
    token = request.cookies.get(SESSION_COOKIE, "")
    tenant_id = tokens.tenant_of(token)
    if tenant_id is None:
        raise HTTPException(401, "Not signed in")
    async with tenant_session(res.sessions, tenant_id) as db:
        ctx = await sessions.load(db, settings, token, request.state.request_id)
    if ctx is None:
        raise HTTPException(401, "Session expired")

    if method not in SAFE_METHODS:
        expected = tokens.csrf_for(settings.secret_key.get_secret_value(), token)
        supplied = request.headers.get("x-csrf-token", "")
        if not hmac.compare_digest(expected.encode(), supplied.encode()):
            raise HTTPException(403, "Missing or invalid CSRF token")

    await ratelimit.hit(
        res.redis,
        "requests",
        (str(ctx.tenant_id), str(ctx.user_id)),
        settings.requests_per_minute,
    )
    if ctx.tenant_requests_per_minute is not None:
        await ratelimit.hit(
            res.redis, "tenant", (str(ctx.tenant_id),), ctx.tenant_requests_per_minute
        )
    request.state.ctx = ctx
    if is_listed(method, path, MFA_PENDING):
        return
    if ctx.mfa_state != "ok":
        raise HTTPException(403, "Multi-factor authentication required")

    try:
        permission = permission_for(method, path)
    except LookupError:
        raise HTTPException(403, "Not permitted") from None
    if permission is not None and permission not in ctx.permissions:
        async with transaction(request) as db:
            audit.record(
                db,
                tenant_id=ctx.tenant_id,
                actor_user_id=ctx.user_id,
                client=audit.client_of(request),
                action="permission.denied",
                resource_type="route",
                resource_id=f"{method} {path}",
                outcome="denied",
                meta={"permission": permission},
            )
        raise HTTPException(403, "Not permitted")
