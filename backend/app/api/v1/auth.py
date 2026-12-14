"""Authentication and session routes."""

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from app.api.deps import CSRF_COOKIE, SESSION_COOKIE, current, resources, transaction
from app.core.config import Settings
from app.models.identity import User, UserSession
from app.schemas.identity import (
    ForgotPasswordRequest,
    LoginRequest,
    LoginResponse,
    MeOut,
    MfaEnrollResponse,
    MfaVerifyRequest,
    PreferencesUpdate,
    ResetPasswordRequest,
    SessionOut,
)
from app.security.keys import keyring
from app.services import audit, auth, oidc, ratelimit, sessions

router = APIRouter()
OIDC_COOKIE = "eap_oidc"


def set_session_cookies(response: Response, settings: Settings, token: str) -> str:
    """Set the session cookie and return the matching CSRF token."""
    csrf = keyring(settings).csrf_for(token)
    max_age = settings.session_absolute_hours * 3600
    for name, value, http_only in ((SESSION_COOKIE, token, True), (CSRF_COOKIE, csrf, False)):
        response.set_cookie(
            name,
            value,
            max_age=max_age,
            path="/",
            secure=settings.secure_cookies,
            httponly=http_only,
            samesite="lax",
        )
    return csrf


def _signed_in(response: Response, request: Request, token: str, mfa: str) -> LoginResponse:
    csrf = set_session_cookies(response, resources(request).settings, token)
    return LoginResponse.model_validate(
        {"mfa_required": mfa != "ok", "mfa_state": mfa, "csrf_token": csrf}
    )


@router.post("/auth/login")
async def login(body: LoginRequest, request: Request, response: Response) -> LoginResponse:
    token, state = await auth.login(
        resources(request),
        audit.client_of(request),
        body.tenant_slug,
        body.email,
        body.password.get_secret_value(),
    )
    return _signed_in(response, request, token, state)


@router.post("/auth/logout", status_code=204, response_model=None)
async def logout(request: Request, response: Response) -> None:
    ctx = current(request)
    async with transaction(request) as db:
        await sessions.revoke(db, ctx.session_id)
        audit.record(
            db,
            tenant_id=ctx.tenant_id,
            actor_user_id=ctx.user_id,
            client=audit.client_of(request),
            action="auth.logout",
            resource_type="session",
            resource_id=ctx.session_id,
        )
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")


@router.post("/auth/refresh")
async def refresh_session(request: Request, response: Response) -> LoginResponse:
    """Rotate the session token. The absolute expiry does not move."""
    ctx = current(request)
    async with transaction(request) as db:
        old = await db.get(UserSession, ctx.session_id)
        user = await db.get(User, ctx.user_id)
        assert old is not None and user is not None  # noqa: S101
        await sessions.revoke(db, old.id)
        token = sessions.create(
            db, resources(request).settings, user, audit.client_of(request), "ok", old.expires_at
        )
    return _signed_in(response, request, token, "ok")


@router.post("/auth/mfa/verify")
async def verify_mfa(body: MfaVerifyRequest, request: Request, response: Response) -> LoginResponse:
    token = await auth.verify_mfa(
        resources(request), audit.client_of(request), current(request), body.code
    )
    return _signed_in(response, request, token, "ok")


@router.post("/auth/mfa/enroll")
async def enroll_mfa(request: Request) -> MfaEnrollResponse:
    uri, codes = await auth.enroll_mfa(
        resources(request), audit.client_of(request), current(request)
    )
    return MfaEnrollResponse(otpauth_uri=uri, recovery_codes=codes)


@router.post("/auth/mfa/disable", status_code=204, response_model=None)
async def disable_mfa(body: MfaVerifyRequest, request: Request) -> None:
    await auth.disable_mfa(
        resources(request), audit.client_of(request), current(request), body.code
    )


async def _limit_by_ip(request: Request, kind: str) -> None:
    await ratelimit.hit(
        resources(request).redis,
        kind,
        (audit.client_of(request).ip or "",),
        resources(request).settings.login_attempts_per_minute,
    )


@router.post("/auth/password/forgot", status_code=202, response_model=None)
async def forgot_password(
    body: ForgotPasswordRequest, request: Request, tasks: BackgroundTasks
) -> None:
    await _limit_by_ip(request, "forgot")
    tasks.add_task(
        auth.forgot_password,
        resources(request),
        audit.client_of(request),
        body.tenant_slug,
        body.email,
    )


@router.post("/auth/password/reset", status_code=204, response_model=None)
async def reset_password(body: ResetPasswordRequest, request: Request) -> None:
    await _limit_by_ip(request, "reset")
    await auth.reset_password(
        resources(request),
        audit.client_of(request),
        body.token,
        body.new_password.get_secret_value(),
    )


@router.get("/auth/oidc/{provider}/login", status_code=302, response_model=None)
async def oidc_login(provider: str, request: Request) -> RedirectResponse:
    settings = resources(request).settings
    url, state = await oidc.start(resources(request), provider)
    response = RedirectResponse(url, 302)
    # Binds the flow to this browser, so nobody can be signed into someone else's account.
    response.set_cookie(
        OIDC_COOKIE,
        state,
        max_age=oidc.STATE_SECONDS,
        path="/",
        secure=settings.secure_cookies,
        httponly=True,
        samesite="lax",
    )
    return response


@router.get("/auth/oidc/{provider}/callback", status_code=302, response_model=None)
async def oidc_callback(
    provider: str, request: Request, code: str = "", state: str = ""
) -> RedirectResponse:
    settings = resources(request).settings
    if not state or state != request.cookies.get(OIDC_COOKIE):
        raise HTTPException(400, "Sign-in expired, please try again")
    token, mfa = await oidc.finish(
        resources(request), audit.client_of(request), provider, code, state
    )
    target = "/chat" if mfa == "ok" else f"/login?mfa={mfa}"
    response = RedirectResponse(f"{settings.public_url}{target}", 302)
    set_session_cookies(response, settings, token)
    response.delete_cookie(OIDC_COOKIE, path="/")
    return response


@router.get("/auth/sessions")
async def list_sessions(request: Request) -> list[SessionOut]:
    ctx = current(request)
    async with transaction(request) as db:
        rows = await db.scalars(
            select(UserSession)
            .where(
                UserSession.user_id == ctx.user_id,
                UserSession.revoked_at.is_(None),
                UserSession.expires_at > sessions.now(),
            )
            .order_by(UserSession.last_seen_at.desc())
        )
        result = [SessionOut.model_validate(row) for row in rows]
    for item in result:
        item.current = item.id == ctx.session_id
    return result


@router.delete("/auth/sessions/{session_id}", status_code=204, response_model=None)
async def revoke_session(session_id: UUID, request: Request) -> None:
    ctx = current(request)
    async with transaction(request) as db:
        target = await db.get(UserSession, session_id)
        if target is None or target.user_id != ctx.user_id:
            raise HTTPException(404, "Session not found")
        await sessions.revoke(db, session_id)
        audit.record(
            db,
            tenant_id=ctx.tenant_id,
            actor_user_id=ctx.user_id,
            client=audit.client_of(request),
            action="auth.session.revoke",
            resource_type="session",
            resource_id=session_id,
        )


def _me(
    request: Request, preferences: dict[str, object], locale: str, mfa_enabled: bool = False
) -> MeOut:
    ctx = current(request)
    # With a second factor outstanding, reveal nothing about privileges yet.
    complete = ctx.mfa_state == "ok"
    return MeOut.model_validate(
        {
            "id": ctx.user_id,
            "tenant_id": ctx.tenant_id,
            "email": ctx.email,
            "display_name": ctx.display_name,
            "roles": sorted(ctx.roles) if complete else [],
            "permissions": sorted(ctx.permissions) if complete else [],
            "department_id": ctx.department_id,
            "clearance_level": ctx.clearance if complete else 0,
            "locale": locale,
            "mfa_state": ctx.mfa_state,
            "mfa_enabled": mfa_enabled,
            "preferences": preferences if complete else {},
        }
    )


@router.get("/users/me")
async def get_me(request: Request) -> MeOut:
    async with transaction(request) as db:
        row = (
            await db.execute(
                select(User.preferences, User.mfa_enabled).where(
                    User.id == current(request).user_id
                )
            )
        ).one_or_none()
    preferences, mfa = (row[0], row[1]) if row else ({}, False)
    return _me(request, preferences or {}, current(request).locale, mfa)


@router.patch("/users/me/preferences")
async def update_preferences(body: PreferencesUpdate, request: Request) -> MeOut:
    changes = body.model_dump(mode="json", exclude_unset=True, exclude_none=True)
    async with transaction(request) as db:
        user = await db.get(User, current(request).user_id)
        assert user is not None  # noqa: S101
        locale = changes.pop("locale", None)
        if locale:
            user.locale = locale
        user.preferences = {**user.preferences, **changes}
        preferences, new_locale = dict(user.preferences), user.locale
    return _me(request, preferences, new_locale)
