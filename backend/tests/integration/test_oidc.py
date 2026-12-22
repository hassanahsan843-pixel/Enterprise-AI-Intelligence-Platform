"""Single sign-on through OpenID Connect, against a fake identity provider.

The provider signs real RS256 tokens and is served by an in-process transport, so every check
the platform makes (state, browser binding, PKCE, nonce, issuer, audience, expiry, verified
email, account linking, group mirroring) runs exactly as in production.
"""

# ruff: noqa: F811  (pytest fixtures are imported and then named as parameters)

import base64
import hashlib
import hmac
import json
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import OidcProvider
from app.core.resources import Resources
from app.main import create_app
from app.models.identity import Group, GroupMember, IdpGroupMapping, User
from app.models.platform import AuditLog
from app.services import oidc
from tests.integration.conftest import Database, Roles
from tests.integration.test_auth_api import Browser, Company, _settings, company  # noqa: F401

ISSUER = "https://idp.example"
CLIENT = "eap-web"
SECRET = "test-only"  # noqa: S105
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwk(key: rsa.RSAPrivateKey, kid: str) -> dict[str, Any]:
    public: dict[str, Any] = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    return public | {"kid": kid, "use": "sig", "alg": "RS256"}


@dataclass
class FakeIdp:
    """What the provider will put in the next ID token, and what it saw."""

    claims: dict[str, Any] = field(default_factory=dict)
    nonce: str = ""
    verifier: str = ""
    challenge: str = ""
    issuer_in_metadata: str = ISSUER
    sign_with: rsa.RSAPrivateKey = KEY
    token_calls: int = 0

    def token(self) -> str:
        now = int(time.time())
        body = {"iss": ISSUER, "aud": CLIENT, "iat": now, "exp": now + 300, "nonce": self.nonce}
        body |= self.claims
        return jwt.encode(
            {k: v for k, v in body.items() if v is not None},
            self.sign_with,
            algorithm="RS256",
            headers={"kid": "k1"},
        )

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": self.issuer_in_metadata,
                    "authorization_endpoint": f"{ISSUER}/authorize",
                    "token_endpoint": f"{ISSUER}/token",
                    "jwks_uri": f"{ISSUER}/jwks",
                },
            )
        if path == "/jwks":
            return httpx.Response(200, json={"keys": [_jwk(KEY, "k1")]})
        if path == "/token":
            self.token_calls += 1
            form = parse_qs(request.content.decode())
            self.verifier = form["code_verifier"][0]
            digest = hashlib.sha256(self.verifier.encode()).digest()
            if base64.urlsafe_b64encode(digest).rstrip(b"=").decode() != self.challenge:
                return httpx.Response(400, json={"error": "invalid_grant"})  # PKCE failed
            return httpx.Response(200, json={"id_token": self.token()})
        return httpx.Response(404)


@pytest.fixture
def idp(monkeypatch: pytest.MonkeyPatch) -> FakeIdp:
    fake = FakeIdp()

    def client(**kwargs: Any) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(fake.handle), **kwargs)

    monkeypatch.setattr(
        oidc, "httpx", SimpleNamespace(AsyncClient=client, HTTPError=httpx.HTTPError)
    )
    return fake


@pytest.fixture
async def sso_app(database: Database, company: Company) -> AsyncIterator[Any]:
    provider = OidcProvider(
        tenant_slug=company.slug, issuer=ISSUER, client_id=CLIENT, client_secret=SECRET
    )
    settings = _settings(database, oidc_providers={"idp": provider})
    application = create_app(settings)
    application.state.resources = Resources(settings)
    await application.state.resources.redis.flushdb()
    yield application
    await application.state.resources.close()


async def begin(browser: Browser, idp: FakeIdp) -> str:
    """Start sign-in; the fake provider remembers the nonce and PKCE challenge."""
    started = await browser.get("/api/v1/auth/oidc/idp/login")
    assert started.status_code == 302, started.text
    query = parse_qs(urlparse(started.headers["location"]).query)
    assert query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"][0].endswith("/backend/api/v1/auth/oidc/idp/callback")
    idp.nonce, idp.challenge = query["nonce"][0], query["code_challenge"][0]
    return query["state"][0]


async def finish(browser: Browser, state: str) -> httpx.Response:
    return await browser.get(f"/api/v1/auth/oidc/idp/callback?code=abc&state={state}")


async def sign_in(browser: Browser, idp: FakeIdp, **claims: Any) -> httpx.Response:
    idp.claims = claims
    return await finish(browser, await begin(browser, idp))


def subject() -> str:
    return uuid.uuid4().hex


async def test_a_new_verified_identity_gets_an_employee_account(
    sso_app: Any, idp: FakeIdp, company: Company, roles: Roles
) -> None:
    email = f"new-{uuid.uuid4().hex[:6]}@{company.slug}.example"
    async with Browser(sso_app) as browser:
        done = await sign_in(
            browser, idp, sub=subject(), email=email, email_verified=True, name="New Person"
        )
        assert done.status_code == 302, done.text
        assert done.headers["location"].endswith("/chat")
        assert "eap_oidc" not in browser.cookies  # the flow cookie is cleared
        me = await browser.get("/api/v1/users/me")
        assert me.status_code == 200
        assert me.json()["email"] == email and "employee" in me.json()["roles"]
    async with async_sessionmaker(roles.platform)() as db:
        logged = await db.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(AuditLog.tenant_id == company.tenant_id, AuditLog.action == "auth.login.sso")
        )
    assert logged == 1


async def test_a_state_works_once_and_only_in_the_browser_that_started_it(
    sso_app: Any, idp: FakeIdp, company: Company
) -> None:
    claims = {"sub": subject(), "email": company.users["employee"].email, "email_verified": True}
    async with Browser(sso_app) as browser, Browser(sso_app) as attacker:
        idp.claims = claims
        state = await begin(browser, idp)
        # A link with someone else's state, opened in another browser, signs nobody in.
        assert (await finish(attacker, state)).status_code == 400
        assert (await finish(browser, state)).status_code == 302
        # Replaying the same state fails even in the right browser.
        browser.cookies.set("eap_oidc", state)
        assert (await finish(browser, state)).status_code == 400
        assert (await browser.get("/api/v1/auth/oidc/idp/callback?code=abc")).status_code == 400
        assert (await browser.get("/api/v1/auth/oidc/nope/login")).status_code == 404


@pytest.mark.parametrize(
    ("claims", "why"),
    [
        ({"email_verified": False}, "unverified address"),
        ({"email_verified": None}, "verification not stated"),
        ({"email_verified": "true"}, "a string is not a verified flag"),
        ({"email": None}, "no address"),
        ({"nonce": "forged"}, "nonce from another flow"),
        ({"aud": "someone-else"}, "token for another client"),
        ({"iss": "https://evil.example"}, "token from another issuer"),
        ({"exp": int(time.time()) - 60}, "expired beyond the 30 s leeway"),
        ({"sub": None}, "no subject"),
    ],
)
async def test_identities_that_must_not_sign_in_are_refused(
    sso_app: Any, idp: FakeIdp, company: Company, roles: Roles, claims: dict[str, Any], why: str
) -> None:
    email = f"x-{uuid.uuid4().hex[:6]}@{company.slug}.example"
    base = {"sub": subject(), "email": email, "email_verified": True}
    async with Browser(sso_app) as browser:
        idp.claims = base | claims
        refused = await finish(browser, await begin(browser, idp))
        assert refused.status_code == 401, why
        assert (await browser.get("/api/v1/users/me")).status_code == 401
    async with async_sessionmaker(roles.platform)() as db:
        assert await db.scalar(select(User).where(User.email == email)) is None, why


async def test_a_token_signed_by_an_unknown_key_is_refused(
    sso_app: Any, idp: FakeIdp, company: Company
) -> None:
    idp.sign_with = OTHER_KEY
    async with Browser(sso_app) as browser:
        refused = await sign_in(
            browser, idp, sub=subject(), email="k@x.example", email_verified=True
        )
    assert refused.status_code == 401


async def test_a_provider_announcing_another_issuer_is_not_trusted(
    sso_app: Any, idp: FakeIdp
) -> None:
    idp.issuer_in_metadata = "https://evil.example"
    async with Browser(sso_app) as browser:
        assert (await browser.get("/api/v1/auth/oidc/idp/login")).status_code == 502


async def test_existing_accounts_are_linked_once_and_admins_never(
    sso_app: Any, idp: FakeIdp, company: Company
) -> None:
    linked = subject()
    async with Browser(sso_app) as browser:
        employee = company.users["employee"].email
        first = await sign_in(browser, idp, sub=linked, email=employee, email_verified=True)
        assert first.status_code == 302
        me = (await browser.get("/api/v1/users/me")).json()
        assert me["id"] == str(company.users["employee"].id)
        # Later sign-ins match the subject, even after the address changes at the provider.
        again = await sign_in(browser, idp, sub=linked, email="moved@x.example")
        assert again.status_code == 302
        assert (await browser.get("/api/v1/users/me")).json()["id"] == me["id"]
        # A second identity cannot take over an account that is already linked.
        hijack = await sign_in(browser, idp, sub=subject(), email=employee, email_verified=True)
        assert hijack.status_code == 401
        # Platform administrators can never be linked to an outside identity.
        admin = company.users["platform"].email
        refused = await sign_in(browser, idp, sub=subject(), email=admin, email_verified=True)
        assert refused.status_code == 401


async def test_mapped_provider_groups_are_mirrored_on_each_sign_in(
    sso_app: Any, idp: FakeIdp, company: Company, roles: Roles
) -> None:
    async with async_sessionmaker(roles.platform, expire_on_commit=False)() as db, db.begin():
        mirrored = Group(tenant_id=company.tenant_id, name="Finance (IdP)", source="idp")
        local = Group(tenant_id=company.tenant_id, name="Book club", source="local")
        db.add_all([mirrored, local])
        await db.flush()
        db.add_all(
            [
                IdpGroupMapping(tenant_id=company.tenant_id, idp_group="fin", group_id=mirrored.id),
                # A mapping to a locally managed group is ignored: the IdP cannot change it.
                IdpGroupMapping(tenant_id=company.tenant_id, idp_group="club", group_id=local.id),
            ]
        )
    who = subject()
    email = f"g-{uuid.uuid4().hex[:6]}@{company.slug}.example"

    async def groups() -> set[uuid.UUID]:
        async with async_sessionmaker(roles.platform)() as db:
            user = await db.scalar(select(User.id).where(User.email == email))
            rows = await db.scalars(select(GroupMember.group_id).where(GroupMember.user_id == user))
            return set(rows)

    async with Browser(sso_app) as browser:
        claims = {"sub": who, "email": email, "email_verified": True}
        await sign_in(browser, idp, **claims, groups=["fin", "club", "unmapped"])
        assert await groups() == {mirrored.id}
        await sign_in(browser, idp, **claims, groups="fin")  # not a list: treated as none
        assert await groups() == set()


def test_id_token_checks_at_their_boundaries() -> None:
    provider = OidcProvider(tenant_slug="t", issuer=ISSUER, client_id=CLIENT, client_secret=SECRET)
    jwks = {"keys": [_jwk(KEY, "k1")]}
    now = int(time.time())

    def make(key: Any = KEY, algorithm: str = "RS256", kid: str = "k1", **claims: Any) -> str:
        body = {"iss": ISSUER, "aud": CLIENT, "sub": "s", "iat": now, "exp": now + 60, "nonce": "n"}
        return jwt.encode(body | claims, key, algorithm=algorithm, headers={"kid": kid})

    assert oidc.verify_id_token(make(), jwks, provider, "n")["sub"] == "s"
    # Expiry leeway is 30 s: 29 s late passes, 31 s late fails.
    assert oidc.verify_id_token(make(exp=now - 29), jwks, provider, "n")
    with pytest.raises(jwt.ExpiredSignatureError):
        oidc.verify_id_token(make(exp=now - 31), jwks, provider, "n")
    # An unknown key id, or two keys with the same id, is refused.
    with pytest.raises(jwt.InvalidTokenError):
        oidc.verify_id_token(make(kid="k2"), jwks, provider, "n")
    with pytest.raises(jwt.InvalidTokenError):
        twice = {"keys": [_jwk(KEY, "k1"), _jwk(OTHER_KEY, "k1")]}
        oidc.verify_id_token(make(), twice, provider, "n")
    # Encryption keys cannot sign.
    with pytest.raises(jwt.InvalidTokenError):
        oidc.verify_id_token(make(), {"keys": [_jwk(KEY, "k1") | {"use": "enc"}]}, provider, "n")
    # Algorithm confusion: an HMAC token keyed with the public key must not verify. PyJWT will
    # not even build one, so it is assembled by hand.
    public_pem = KEY.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    header = {"alg": "HS256", "typ": "JWT", "kid": "k1"}
    payload = {"iss": ISSUER, "aud": CLIENT, "sub": "s", "iat": now, "exp": now + 60, "nonce": "n"}
    signing_input = b".".join(
        base64.urlsafe_b64encode(json.dumps(part).encode()).rstrip(b"=")
        for part in (header, payload)
    )
    mac = hmac.new(public_pem, signing_input, hashlib.sha256).digest()
    confused = (signing_input + b"." + base64.urlsafe_b64encode(mac).rstrip(b"=")).decode()
    with pytest.raises(jwt.InvalidTokenError):
        oidc.verify_id_token(confused, jwks, provider, "n")
    # Unsigned tokens are refused.
    unsigned = jwt.encode(
        {"iss": ISSUER, "aud": CLIENT, "sub": "s", "iat": now, "exp": now + 60, "nonce": "n"},
        None,
        algorithm="none",
        headers={"kid": "k1"},
    )
    with pytest.raises(jwt.InvalidTokenError):
        oidc.verify_id_token(unsigned, jwks, provider, "n")
    for missing in ("exp", "iat", "sub"):
        body = {"iss": ISSUER, "aud": CLIENT, "sub": "s", "iat": now, "exp": now + 60, "nonce": "n"}
        del body[missing]
        token = jwt.encode(body, KEY, algorithm="RS256", headers={"kid": "k1"})
        with pytest.raises(jwt.MissingRequiredClaimError):
            oidc.verify_id_token(token, jwks, provider, "n")
