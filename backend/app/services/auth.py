"""Sign-in, second factor and password reset."""

import time
from datetime import timedelta
from uuid import UUID

import pyotp
from fastapi import HTTPException
from sqlalchemy import select, text, update

from app.core.context import RequestContext
from app.core.db import tenant_session
from app.core.resources import Resources
from app.models.identity import PasswordResetToken, User, UserMfa, UserSession
from app.security import passwords, tokens
from app.security.keys import keyring
from app.services import audit, mail, ratelimit, sessions
from app.services.audit import Client

BAD_CREDENTIALS = "Incorrect company, email or password"
MFA_ATTEMPTS = 5
RESET_MAILS_PER_HOUR = 3
RESET_LIFETIME = timedelta(minutes=30)
INVITE_LIFETIME = timedelta(hours=24)


async def find_tenant(res: Resources, slug: str) -> UUID | None:
    """The one lookup that happens before a tenant is known."""
    async with res.sessions() as db:
        row = (
            await db.execute(
                text("SELECT id, status FROM auth_tenant_by_slug(:slug)"), {"slug": slug}
            )
        ).first()
    return row.id if row and row.status == "active" else None


async def login(
    res: Resources, client: Client, tenant_slug: str, email: str, password: str
) -> tuple[str, str]:
    """Return (session token, mfa state) or raise 401/429."""
    settings = res.settings
    account = (tenant_slug.lower(), email.lower())
    await ratelimit.check_locked(res.redis, *account)
    await ratelimit.hit(
        res.redis, "login", (*account, client.ip or ""), settings.login_attempts_per_minute
    )

    tenant_id = await find_tenant(res, tenant_slug)
    user = None
    if tenant_id is not None:
        async with tenant_session(res.sessions, tenant_id) as db:
            user = await db.scalar(
                select(User).where(User.email == email, User.deleted_at.is_(None))
            )
    # Always verify, even for unknown accounts, so timing reveals nothing.
    valid = await passwords.verify_password(user.password_hash if user else None, password)

    if tenant_id is None or user is None or not valid or user.status != "active":
        await ratelimit.record_failure(res.redis, settings.lockout_threshold, *account)
        if tenant_id is not None:
            async with tenant_session(res.sessions, tenant_id) as db:
                audit.record(
                    db,
                    tenant_id=tenant_id,
                    actor_user_id=user.id if user else None,
                    client=client,
                    action="auth.login",
                    resource_type="session",
                    outcome="denied",
                )
        raise HTTPException(401, BAD_CREDENTIALS)

    await ratelimit.clear_failures(res.redis, *account)
    async with tenant_session(res.sessions, user.tenant_id, user.id) as db:
        state = await sessions.required_mfa_state(db, user)
        token = sessions.create(db, settings, user, client, state)
        await db.execute(
            update(User).where(User.id == user.id).values(last_login_at=sessions.now())
        )
        audit.record(
            db,
            tenant_id=user.tenant_id,
            actor_user_id=user.id,
            client=client,
            action="auth.login",
            resource_type="session",
            meta={"mfa": state},
        )
    return token, state


async def enroll_mfa(res: Resources, client: Client, ctx: RequestContext) -> tuple[str, list[str]]:
    # "verify" must not reach this: re-enrolling would replace the factor being asked for.
    if ctx.mfa_state == "verify":
        raise HTTPException(403, "Multi-factor authentication required")
    secret = pyotp.random_base32()
    codes = tokens.recovery_codes()
    async with tenant_session(res.sessions, ctx.tenant_id, ctx.user_id) as db:
        user = await db.get(User, ctx.user_id, with_for_update=True)
        if user is None or user.mfa_enabled:
            raise HTTPException(409, "Multi-factor authentication is already enabled")
        factor = await db.get(UserMfa, ctx.user_id)
        if factor is None:
            factor = UserMfa(tenant_id=ctx.tenant_id, user_id=ctx.user_id)
            db.add(factor)
        factor.totp_secret_enc = keyring(res.settings).encrypt(secret)
        factor.recovery_code_hashes = [tokens.digest(code) for code in codes]
        factor.last_totp_step = None
        audit.record(
            db,
            tenant_id=ctx.tenant_id,
            actor_user_id=ctx.user_id,
            client=client,
            action="auth.mfa.enroll",
            resource_type="user",
            resource_id=ctx.user_id,
        )
    return pyotp.TOTP(secret).provisioning_uri(ctx.email, issuer_name="EAP"), codes


async def verify_mfa(res: Resources, client: Client, ctx: RequestContext, code: str) -> str:
    """Check a TOTP or recovery code and return a rotated, fully signed-in session token."""
    try:
        await ratelimit.hit(res.redis, "mfa", (str(ctx.user_id),), MFA_ATTEMPTS, window=300)
    except HTTPException:
        async with tenant_session(res.sessions, ctx.tenant_id, ctx.user_id) as db:
            await sessions.revoke(db, ctx.session_id)
        raise

    token: str | None = None
    async with tenant_session(res.sessions, ctx.tenant_id, ctx.user_id) as db:
        factor = await db.get(UserMfa, ctx.user_id, with_for_update=True)
        user = await db.get(User, ctx.user_id)
        session = await db.get(UserSession, ctx.session_id)
        if factor is None or factor.totp_secret_enc is None or user is None or session is None:
            raise HTTPException(409, "Multi-factor authentication is not set up")

        secret = keyring(res.settings).decrypt(factor.totp_secret_enc)
        step = tokens.totp_step(secret, code, time.time(), factor.last_totp_step)
        recovery = tokens.digest(code.strip().lower())
        passed = False
        if step is not None:
            factor.last_totp_step = step
            passed = True
        elif user.mfa_enabled and recovery in factor.recovery_code_hashes:
            factor.recovery_code_hashes = [h for h in factor.recovery_code_hashes if h != recovery]
            passed = True

        if passed:
            user.mfa_enabled = True
            await sessions.revoke(db, ctx.session_id)
            expiry = session.expires_at if ctx.mfa_state == "ok" else None
            token = sessions.create(db, res.settings, user, client, "ok", expiry)
        audit.record(
            db,
            tenant_id=ctx.tenant_id,
            actor_user_id=ctx.user_id,
            client=client,
            action="auth.mfa.verify",
            resource_type="user",
            resource_id=ctx.user_id,
            outcome="allowed" if passed else "denied",
        )
    if token is None:
        raise HTTPException(401, "Incorrect code")
    return token


async def disable_mfa(res: Resources, client: Client, ctx: RequestContext, code: str) -> None:
    """Turn the second factor off, proven with a current code. Refused where a role needs it."""
    await ratelimit.hit(res.redis, "mfa", (str(ctx.user_id),), MFA_ATTEMPTS, window=300)
    async with tenant_session(res.sessions, ctx.tenant_id, ctx.user_id) as db:
        user = await db.get(User, ctx.user_id, with_for_update=True)
        factor = await db.get(UserMfa, ctx.user_id, with_for_update=True)
        if user is None or factor is None or factor.totp_secret_enc is None or not user.mfa_enabled:
            raise HTTPException(409, "Multi-factor authentication is not enabled")
        user.mfa_enabled = False
        if await sessions.required_mfa_state(db, user) == "enroll":
            raise HTTPException(403, "Your role requires multi-factor authentication")
        secret = keyring(res.settings).decrypt(factor.totp_secret_enc)
        step = tokens.totp_step(secret, code, time.time(), factor.last_totp_step)
        if step is None:
            raise HTTPException(401, "Incorrect code")
        await db.delete(factor)
        audit.record(
            db,
            tenant_id=ctx.tenant_id,
            actor_user_id=ctx.user_id,
            client=client,
            action="auth.mfa.disable",
            resource_type="user",
            resource_id=ctx.user_id,
        )


async def send_reset_link(
    res: Resources, tenant_id: UUID, user_id: UUID, client: Client, invite: bool = False
) -> None:
    token = tokens.new_token(tenant_id)
    async with tenant_session(res.sessions, tenant_id) as db:
        user = await db.get(User, user_id)
        if user is None or user.status == "disabled" or user.deleted_at is not None:
            return
        db.add(
            PasswordResetToken(
                tenant_id=tenant_id,
                user_id=user.id,
                token_hash=tokens.digest(token),
                expires_at=sessions.now() + (INVITE_LIFETIME if invite else RESET_LIFETIME),
            )
        )
        audit.record(
            db,
            tenant_id=tenant_id,
            actor_user_id=user.id,
            client=client,
            action="auth.password.reset_requested",
            resource_type="user",
            resource_id=user.id,
        )
        email = user.email
    await mail.send_password_link(res.settings, email, token, invite)


async def forgot_password(res: Resources, client: Client, tenant_slug: str, email: str) -> None:
    """Runs after the response is sent, so timing does not reveal whether the account exists."""
    tenant_id = await find_tenant(res, tenant_slug)
    if tenant_id is None:
        return
    async with tenant_session(res.sessions, tenant_id) as db:
        user_id = await db.scalar(select(User.id).where(User.email == email))
    # At most a few mails per account per hour, however many addresses ask: otherwise anyone
    # could flood an inbox. Silent, so the answer never tells whether the account exists.
    if user_id is not None and await ratelimit.allow(
        res.redis, "forgot-account", (str(tenant_id), str(user_id)), RESET_MAILS_PER_HOUR, 3600
    ):
        await send_reset_link(res, tenant_id, user_id, client)


async def reset_password(res: Resources, client: Client, token: str, new_password: str) -> None:
    invalid = HTTPException(400, "This link is invalid or has expired")
    tenant_id = tokens.tenant_of(token)
    if tenant_id is None:
        raise invalid
    async with tenant_session(res.sessions, tenant_id) as db:
        reset = await db.scalar(
            select(PasswordResetToken)
            .where(PasswordResetToken.token_hash == tokens.digest(token))
            .with_for_update()
        )
        if reset is None or reset.used_at is not None or reset.expires_at <= sessions.now():
            raise invalid
        user = await db.get(User, reset.user_id)
        if user is None or user.status == "disabled" or user.deleted_at is not None:
            raise invalid
        try:
            await passwords.check_policy(
                new_password, user.email, res.settings.check_breached_passwords
            )
        except passwords.WeakPassword as exc:
            raise HTTPException(422, str(exc)) from exc
        user.password_hash = await passwords.hash_password(new_password)
        user.status = "active"
        reset.used_at = sessions.now()
        await sessions.revoke_all(db, user.id)
        audit.record(
            db,
            tenant_id=tenant_id,
            actor_user_id=user.id,
            client=client,
            action="auth.password.reset",
            resource_type="user",
            resource_id=user.id,
        )
