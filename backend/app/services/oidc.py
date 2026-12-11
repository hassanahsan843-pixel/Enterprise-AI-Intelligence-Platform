"""OpenID Connect sign-in: authorization code flow with PKCE, state and nonce."""

import base64
import hashlib
import json
import secrets
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import OidcProvider
from app.core.db import tenant_session
from app.core.resources import Resources
from app.models.identity import Group, GroupMember, IdpGroupMapping, Role, User, UserRole
from app.services import audit, sessions
from app.services.audit import Client

STATE_SECONDS = 600
ALGORITHMS = ["RS256", "ES256"]
FAILED = "Single sign-on failed"


def _provider(res: Resources, name: str) -> OidcProvider:
    provider = res.settings.oidc_providers.get(name)
    if provider is None:
        raise HTTPException(404, "Unknown identity provider")
    return provider


def _redirect_uri(res: Resources, name: str) -> str:
    # Through the web origin's proxy, so the session cookie lands on that origin.
    return f"{res.settings.public_url}/backend/api/v1/auth/oidc/{name}/callback"


async def _get_json(url: str) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=5) as client:
        response = await client.get(url)
        response.raise_for_status()
        result: dict[str, Any] = response.json()
        return result


async def _discover(provider: OidcProvider) -> dict[str, Any]:
    url = provider.discovery_url or (
        provider.issuer.rstrip("/") + "/.well-known/openid-configuration"
    )
    try:
        metadata = await _get_json(url)
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, "Identity provider is unavailable") from exc
    if metadata.get("issuer") != provider.issuer:
        raise HTTPException(502, "Identity provider is misconfigured")
    return metadata


async def start(res: Resources, name: str) -> tuple[str, str]:
    provider = _provider(res, name)
    metadata = await _discover(provider)
    state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    await res.redis.set(
        f"oidc:{state}",
        json.dumps({"provider": name, "nonce": nonce, "verifier": verifier}),
        ex=STATE_SECONDS,
    )
    query = urlencode(
        {
            "response_type": "code",
            "client_id": provider.client_id,
            "redirect_uri": _redirect_uri(res, name),
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge.decode(),
            "code_challenge_method": "S256",
        }
    )
    return f"{metadata['authorization_endpoint']}?{query}", state


def verify_id_token(
    token: str, jwks: dict[str, Any], provider: OidcProvider, nonce: str
) -> dict[str, Any]:
    """Validate signature, issuer, audience, expiry and nonce. Only asymmetric algorithms."""
    kid = jwt.get_unverified_header(token).get("kid")
    keys = [k for k in jwks.get("keys", []) if k.get("kid") == kid and k.get("use", "sig") == "sig"]
    if len(keys) != 1:
        raise jwt.InvalidTokenError("no matching signing key")
    claims: dict[str, Any] = jwt.decode(
        token,
        jwt.PyJWK(keys[0]).key,
        algorithms=ALGORITHMS,
        audience=provider.client_id,
        issuer=provider.issuer,
        options={"require": ["exp", "iat", "sub", "aud", "iss"]},
        leeway=30,
    )
    if claims.get("nonce") != nonce:
        raise jwt.InvalidTokenError("nonce mismatch")
    return claims


async def finish(
    res: Resources, client: Client, name: str, code: str, state: str
) -> tuple[str, str]:
    """Exchange the code, validate the identity and return (session token, mfa state)."""
    from app.services.auth import find_tenant  # avoids an import cycle

    provider = _provider(res, name)
    stored = await res.redis.getdel(f"oidc:{state}")
    if stored is None or not code:
        raise HTTPException(400, "Sign-in expired, please try again")
    flow = json.loads(stored)
    if flow["provider"] != name:
        raise HTTPException(400, FAILED)
    metadata = await _discover(provider)
    try:
        async with httpx.AsyncClient(timeout=5) as http:
            response = await http.post(
                metadata["token_endpoint"],
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": _redirect_uri(res, name),
                    "client_id": provider.client_id,
                    "client_secret": provider.client_secret.get_secret_value(),
                    "code_verifier": flow["verifier"],
                },
            )
            response.raise_for_status()
            id_token = response.json()["id_token"]
        jwks = await _get_json(metadata["jwks_uri"])
        claims = verify_id_token(id_token, jwks, provider, flow["nonce"])
    except (httpx.HTTPError, jwt.PyJWTError, KeyError, ValueError) as exc:
        raise HTTPException(401, FAILED) from exc

    tenant_id = await find_tenant(res, provider.tenant_slug)
    if tenant_id is None:
        raise HTTPException(401, FAILED)
    async with tenant_session(res.sessions, tenant_id) as db:
        user = await _provision(db, tenant_id, provider, claims)
        if user is not None:
            await _sync_groups(db, tenant_id, user, claims.get(provider.group_claim))
            mfa = await sessions.required_mfa_state(db, user)
            token = sessions.create(db, res.settings, user, client, mfa)
            user.last_login_at = sessions.now()
        audit.record(
            db,
            tenant_id=tenant_id,
            actor_user_id=user.id if user else None,
            client=client,
            action="auth.login.sso",
            resource_type="session",
            outcome="allowed" if user else "denied",
            meta={"provider": name},
        )
    if user is None:
        raise HTTPException(401, FAILED)
    return token, mfa


async def _provision(
    db: AsyncSession, tenant_id: Any, provider: OidcProvider, claims: dict[str, Any]
) -> User | None:
    """Find, link or create the user. None means this identity may not sign in."""
    subject = f"{provider.issuer}|{claims['sub']}"
    user = await db.scalar(select(User).where(User.external_idp_subject == subject))
    if user is None:
        email = claims.get("email")
        # Linking by an unverified address would let anyone claim an account.
        if not email or claims.get("email_verified") is not True:
            return None
        user = await db.scalar(select(User).where(User.email == email))
        if user is None:
            user = User(
                tenant_id=tenant_id,
                email=email,
                display_name=str(claims.get("name") or email)[:200],
                status="active",
                external_idp_subject=subject,
            )
            db.add(user)
            await db.flush()
            employee = await db.scalar(
                select(Role.id).where(Role.name == "employee", Role.tenant_id.is_(None))
            )
            db.add(UserRole(tenant_id=tenant_id, user_id=user.id, role_id=employee))
        elif user.external_idp_subject is not None or "platform_admin" in (
            await sessions.role_names(db, user.id)
        ):
            return None
        else:
            user.external_idp_subject = subject
            if user.status == "invited":
                user.status = "active"
    if user.status != "active" or user.deleted_at is not None:
        return None
    return user


async def _sync_groups(db: AsyncSession, tenant_id: Any, user: User, claim: Any) -> None:
    """Mirror mapped IdP groups. Only memberships of mapped, IdP-sourced groups change."""
    names = {str(item) for item in claim} if isinstance(claim, list) else set()
    mappings = (
        await db.execute(
            select(IdpGroupMapping.idp_group, IdpGroupMapping.group_id)
            .join(Group, Group.id == IdpGroupMapping.group_id)
            .where(Group.source == "idp")
        )
    ).all()
    managed = [group_id for _, group_id in mappings]
    await db.execute(
        delete(GroupMember).where(GroupMember.user_id == user.id, GroupMember.group_id.in_(managed))
    )
    for group_id in {group_id for idp_group, group_id in mappings if idp_group in names}:
        db.add(GroupMember(tenant_id=tenant_id, group_id=group_id, user_id=user.id))
