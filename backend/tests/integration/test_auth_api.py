"""Sign-in, sessions, MFA, authorization and cross-tenant access, through the real API."""

import os
import re
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from typing import Any

import httpx
import pyotp
import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import Settings
from app.core.resources import Resources
from app.main import create_app
from app.models.identity import Department, Group, Role, Tenant, User, UserRole, UserSession
from app.models.platform import AuditLog
from app.security import passwords
from app.services import mail
from tests.integration.conftest import Database, Roles

PASSWORD = "correct-horse-battery-9"  # noqa: S105
REDIS_URL = os.environ.get("EAP_REDIS_URL", "redis://localhost:6379/15")


@dataclass
class Account:
    id: uuid.UUID
    email: str


@dataclass
class Company:
    tenant_id: uuid.UUID
    slug: str
    department_id: uuid.UUID
    group_id: uuid.UUID
    role_id: uuid.UUID
    users: dict[str, Account] = field(default_factory=dict)


async def make_company(roles: Roles) -> Company:
    marker = uuid.uuid4().hex[:8]
    hashed = await passwords.hash_password(PASSWORD)
    async with async_sessionmaker(roles.platform, expire_on_commit=False)() as db, db.begin():
        tenant = Tenant(slug=f"c-{marker}", name=marker)
        db.add(tenant)
        await db.flush()
        department = Department(tenant_id=tenant.id, name="HR", code="HR")
        group = Group(tenant_id=tenant.id, name="g")
        role = Role(tenant_id=tenant.id, name="custom")
        db.add_all([department, group, role])
        await db.flush()
        company = Company(tenant.id, tenant.slug, department.id, group.id, role.id)
        system = {
            r.name: r.id for r in await db.scalars(select(Role).where(Role.tenant_id.is_(None)))
        }
        for key, role_name, clearance in (
            ("employee", "employee", 1),
            ("admin", "tenant_admin", 2),
            ("platform", "platform_admin", 3),
        ):
            user = User(
                tenant_id=tenant.id,
                email=f"{key}@{marker}.example",
                display_name=key,
                status="active",
                password_hash=hashed,
                clearance_level=clearance,
            )
            db.add(user)
            await db.flush()
            db.add(UserRole(tenant_id=tenant.id, user_id=user.id, role_id=system[role_name]))
            company.users[key] = Account(user.id, user.email)
    return company


@pytest.fixture
async def company(roles: Roles) -> Company:
    return await make_company(roles)


@pytest.fixture
async def other(roles: Roles) -> Company:
    return await make_company(roles)


def _settings(database: Database, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "environment": "test",
        "database_url": database.app,
        "redis_url": REDIS_URL,
        "login_attempts_per_minute": 1000,
        "requests_per_minute": 10_000,
    }
    return Settings(**(values | overrides))


@pytest.fixture
async def settings(database: Database) -> Settings:
    return _settings(database)


@pytest.fixture
async def app(settings: Settings) -> AsyncIterator[Any]:
    application = create_app(settings)
    application.state.resources = Resources(settings)
    await application.state.resources.redis.flushdb()
    yield application
    await application.state.resources.close()


class Browser(httpx.AsyncClient):
    """Keeps cookies and sends the CSRF header, like the web app does."""

    def __init__(self, app: Any) -> None:
        super().__init__(transport=httpx.ASGITransport(app=app), base_url="http://test")

    async def send(self, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        csrf = self.cookies.get("eap_csrf")
        if csrf and "x-csrf-token" not in request.headers:
            request.headers["x-csrf-token"] = csrf
        return await super().send(request, **kwargs)

    async def sign_in(self, company: Company, who: str, password: str = PASSWORD) -> httpx.Response:
        self.cookies.clear()
        return await self.post(
            "/api/v1/auth/login",
            json={
                "tenant_slug": company.slug,
                "email": company.users[who].email,
                "password": password,
            },
        )

    async def enroll(self) -> tuple[pyotp.TOTP, list[str]]:
        response = await self.post("/api/v1/auth/mfa/enroll")
        assert response.status_code == 200, response.text
        body = response.json()
        secret = re.search(r"secret=([A-Z2-7]+)", body["otpauth_uri"])
        assert secret
        return pyotp.TOTP(secret.group(1)), body["recovery_codes"]


@pytest.fixture
async def browser(app: Any) -> AsyncIterator[Browser]:
    async with Browser(app) as client:
        yield client


@pytest.fixture
async def second(app: Any) -> AsyncIterator[Browser]:
    async with Browser(app) as client:
        yield client


async def admin_in(browser: Browser, company: Company, who: str = "admin") -> None:
    """Sign in an administrator and complete the mandatory MFA enrollment."""
    assert (await browser.sign_in(company, who)).json()["mfa_state"] == "enroll"
    totp, _ = await browser.enroll()
    response = await browser.post("/api/v1/auth/mfa/verify", json={"code": totp.now()})
    assert response.status_code == 200, response.text


async def audit_rows(roles: Roles, company: Company, action: str) -> list[AuditLog]:
    async with async_sessionmaker(roles.platform)() as db:
        query = select(AuditLog).where(
            AuditLog.tenant_id == company.tenant_id, AuditLog.action == action
        )
        return list(await db.scalars(query))


# --- sign-in and sessions ------------------------------------------------------------


async def test_login_sets_protected_cookie(
    browser: Browser, company: Company, roles: Roles
) -> None:
    response = await browser.sign_in(company, "employee")
    assert response.status_code == 200 and response.json()["mfa_state"] == "ok"
    session_cookie = next(
        c for c in response.headers.get_list("set-cookie") if c.startswith("eap_session=")
    )
    assert "HttpOnly" in session_cookie and "SameSite=lax" in session_cookie
    me = await browser.get("/api/v1/users/me")
    assert me.json()["email"] == company.users["employee"].email
    assert "documents.read" in me.json()["permissions"]
    assert "users.manage" not in me.json()["permissions"]
    assert len(await audit_rows(roles, company, "auth.login")) == 1


async def test_failures_look_identical(browser: Browser, company: Company, roles: Roles) -> None:
    wrong = await browser.sign_in(company, "employee", "wrong-password-123")
    unknown_user = await browser.post(
        "/api/v1/auth/login",
        json={"tenant_slug": company.slug, "email": "nobody@x.example", "password": "x" * 12},
    )
    unknown_company = await browser.post(
        "/api/v1/auth/login",
        json={"tenant_slug": "no-such", "email": "nobody@x.example", "password": "x" * 12},
    )
    answers = {(r.status_code, r.json()["detail"]) for r in (wrong, unknown_user, unknown_company)}
    assert len(answers) == 1 and answers.pop()[0] == 401
    assert {r.outcome for r in await audit_rows(roles, company, "auth.login")} == {"denied"}


async def test_session_token_is_never_taken_from_the_client(
    browser: Browser, company: Company
) -> None:
    planted = f"{company.tenant_id.hex}.attacker-chosen"
    browser.cookies.set("eap_session", planted)
    assert (await browser.get("/api/v1/users/me")).status_code == 401
    response = await browser.post(
        "/api/v1/auth/login",
        json={
            "tenant_slug": company.slug,
            "email": company.users["employee"].email,
            "password": PASSWORD,
        },
        headers={"cookie": f"eap_session={planted}"},
    )
    assert response.status_code == 200
    assert response.cookies["eap_session"] != planted


@pytest.mark.parametrize("change", ["expired", "idle", "revoked", "disabled"])
async def test_dead_sessions_are_refused(
    browser: Browser, company: Company, roles: Roles, change: str
) -> None:
    await browser.sign_in(company, "employee")
    user_id = company.users["employee"].id
    past = datetime.now(UTC) - timedelta(hours=1)
    values = {
        "expired": {"expires_at": past},
        "idle": {"last_seen_at": past},
        "revoked": {"revoked_at": past},
    }
    async with roles.platform.begin() as conn:
        if change == "disabled":
            await conn.execute(update(User).where(User.id == user_id).values(status="disabled"))
        else:
            await conn.execute(
                update(UserSession).where(UserSession.user_id == user_id).values(**values[change])
            )
    assert (await browser.get("/api/v1/users/me")).status_code == 401


async def test_logout_and_refresh_kill_the_old_token(
    browser: Browser, second: Browser, company: Company
) -> None:
    await browser.sign_in(company, "employee")
    old = browser.cookies["eap_session"]
    assert (await browser.post("/api/v1/auth/refresh")).status_code == 200
    second.cookies.set("eap_session", old)
    assert (await second.get("/api/v1/users/me")).status_code == 401
    current = browser.cookies["eap_session"]
    assert (await browser.post("/api/v1/auth/logout")).status_code == 204
    second.cookies.set("eap_session", current)
    assert (await second.get("/api/v1/users/me")).status_code == 401


async def test_writes_need_csrf_token_and_known_origin(browser: Browser, company: Company) -> None:
    await browser.sign_in(company, "employee")
    url = "/api/v1/users/me/preferences"
    body = {"theme": "dark"}
    missing = await browser.patch(url, json=body, headers={"x-csrf-token": ""})
    wrong = await browser.patch(url, json=body, headers={"x-csrf-token": "0" * 64})
    foreign = await browser.patch(url, json=body, headers={"origin": "https://evil.example"})
    assert (missing.status_code, wrong.status_code, foreign.status_code) == (403, 403, 403)
    ok = await browser.patch(url, json=body)
    assert ok.json()["preferences"] == {"theme": "dark"}


async def test_large_bodies_are_refused(browser: Browser) -> None:
    response = await browser.post(
        "/api/v1/auth/login",
        content=b"x" * 2_000_000,
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 413


async def test_repeated_failures_lock_the_account(
    database: Database, company: Company, roles: Roles
) -> None:
    settings = _settings(database, lockout_threshold=3)
    application = create_app(settings)
    application.state.resources = Resources(settings)
    await application.state.resources.redis.flushdb()
    async with Browser(application) as client:
        for _ in range(3):
            assert (
                await client.sign_in(company, "employee", "wrong-password-1")
            ).status_code == 401
        locked = await client.sign_in(company, "employee")
    await application.state.resources.close()
    assert locked.status_code == 429 and int(locked.headers["retry-after"]) > 0


async def test_users_can_end_only_their_own_sessions(
    browser: Browser, second: Browser, company: Company
) -> None:
    await browser.sign_in(company, "employee")
    await second.sign_in(company, "employee")
    listed = (await browser.get("/api/v1/auth/sessions")).json()
    assert len(listed) == 2 and sum(s["current"] for s in listed) == 1
    other_id = next(s["id"] for s in listed if not s["current"])
    assert (await browser.delete(f"/api/v1/auth/sessions/{other_id}")).status_code == 204
    assert (await second.get("/api/v1/users/me")).status_code == 401
    missing = await browser.delete(f"/api/v1/auth/sessions/{uuid.uuid4()}")
    assert missing.status_code == 404


# --- multi-factor authentication -----------------------------------------------------


async def test_admin_must_enroll_before_doing_anything(browser: Browser, company: Company) -> None:
    assert (await browser.sign_in(company, "admin")).json()["mfa_state"] == "enroll"
    pending_token = browser.cookies["eap_session"]
    assert (await browser.get("/api/v1/admin/users")).status_code == 403
    me = (await browser.get("/api/v1/users/me")).json()
    assert me["permissions"] == [] and me["roles"] == []
    totp, _ = await browser.enroll()
    assert (
        await browser.post("/api/v1/auth/mfa/verify", json={"code": "000000"})
    ).status_code == 401
    assert (
        await browser.post("/api/v1/auth/mfa/verify", json={"code": totp.now()})
    ).status_code == 200
    assert browser.cookies["eap_session"] != pending_token
    assert (await browser.get("/api/v1/admin/users")).status_code == 200


async def test_codes_cannot_be_replayed_or_the_factor_replaced(
    browser: Browser, company: Company
) -> None:
    await browser.sign_in(company, "admin")
    totp, recovery = await browser.enroll()
    code = totp.now()
    await browser.post("/api/v1/auth/mfa/verify", json={"code": code})

    assert (await browser.sign_in(company, "admin")).json()["mfa_state"] == "verify"
    # A stolen password must not be enough to register a new authenticator.
    assert (await browser.post("/api/v1/auth/mfa/enroll")).status_code == 403
    assert (await browser.post("/api/v1/auth/mfa/verify", json={"code": code})).status_code == 401
    used = {"code": recovery[0]}
    assert (await browser.post("/api/v1/auth/mfa/verify", json=used)).status_code == 200
    await browser.sign_in(company, "admin")
    assert (await browser.post("/api/v1/auth/mfa/verify", json=used)).status_code == 401


async def test_code_guessing_ends_the_session(browser: Browser, company: Company) -> None:
    await browser.sign_in(company, "admin")
    await browser.enroll()
    for _ in range(5):
        await browser.post("/api/v1/auth/mfa/verify", json={"code": "000000"})
    assert (
        await browser.post("/api/v1/auth/mfa/verify", json={"code": "000000"})
    ).status_code == 429
    assert (await browser.get("/api/v1/users/me")).status_code == 401


# --- password reset ------------------------------------------------------------------


@pytest.fixture
def outbox(monkeypatch: pytest.MonkeyPatch) -> list[EmailMessage]:
    sent: list[EmailMessage] = []
    monkeypatch.setattr(mail, "_send", lambda _settings, message: sent.append(message))
    return sent


async def test_rate_limit_counters_at_their_boundary(app: Any) -> None:
    from fastapi import HTTPException

    from app.services import ratelimit

    redis = app.state.resources.redis
    parts = (uuid.uuid4().hex,)
    for _ in range(3):
        await ratelimit.hit(redis, "bva", parts, limit=3, window=30)  # exactly at the limit
    with pytest.raises(HTTPException) as caught:
        await ratelimit.hit(redis, "bva", parts, limit=3, window=30)  # one over
    assert caught.value.status_code == 429
    assert 1 <= int(caught.value.headers["Retry-After"]) <= 30
    # Every counter expires, including one created by a single call.
    assert 0 < await redis.ttl(ratelimit._key("bva", *parts)) <= 30
    other = (uuid.uuid4().hex,)
    assert [await ratelimit.allow(redis, "bva", other, 2) for _ in range(3)] == [True, True, False]
    assert await redis.ttl(ratelimit._key("bva", *other)) > 0


async def test_reset_mails_are_capped_per_account_without_saying_so(
    browser: Browser, company: Company, outbox: list[EmailMessage]
) -> None:
    from app.services.auth import RESET_MAILS_PER_HOUR

    body = {"tenant_slug": company.slug, "email": company.users["employee"].email}
    for _ in range(RESET_MAILS_PER_HOUR + 2):
        response = await browser.post("/api/v1/auth/password/forgot", json=body)
        assert response.status_code == 202  # the same answer, sent or not
    assert len(outbox) == RESET_MAILS_PER_HOUR  # the 3rd is sent, the 4th and 5th are not
    other = {"tenant_slug": company.slug, "email": company.users["admin"].email}
    assert (await browser.post("/api/v1/auth/password/forgot", json=other)).status_code == 202
    assert len(outbox) == RESET_MAILS_PER_HOUR + 1  # the cap is per account


async def test_password_reset(
    browser: Browser, second: Browser, company: Company, outbox: list[EmailMessage]
) -> None:
    await second.sign_in(company, "employee")
    email = company.users["employee"].email
    for address in (email, "nobody@x.example"):
        response = await browser.post(
            "/api/v1/auth/password/forgot", json={"tenant_slug": company.slug, "email": address}
        )
        assert response.status_code == 202
    assert len(outbox) == 1
    link = re.search(r"#token=(\S+)", outbox[0].get_content())
    assert link
    url, new = "/api/v1/auth/password/reset", "another-long-passphrase-7"
    weak = await browser.post(url, json={"token": link.group(1), "new_password": "aaaaaaaaaaaa"})
    assert weak.status_code == 422
    assert (
        await browser.post(url, json={"token": link.group(1), "new_password": new})
    ).status_code == 204
    assert (
        await browser.post(url, json={"token": link.group(1), "new_password": new})
    ).status_code == 400
    assert (await second.get("/api/v1/users/me")).status_code == 401
    assert (await browser.sign_in(company, "employee", new)).status_code == 200
    assert (await browser.sign_in(company, "employee")).status_code == 401


# --- authorization -------------------------------------------------------------------


async def test_employee_is_refused_and_it_is_recorded(
    browser: Browser, company: Company, roles: Roles
) -> None:
    await browser.sign_in(company, "employee")
    for path in ("users", "roles", "policies", "audit-logs", "tenants"):
        assert (await browser.get(f"/api/v1/admin/{path}")).status_code == 403
    assert len(await audit_rows(roles, company, "permission.denied")) == 5


async def test_administrators_cannot_escalate(
    browser: Browser, company: Company, roles: Roles
) -> None:
    await admin_in(browser, company)
    async with roles.platform.connect() as conn:
        platform_role = await conn.scalar(
            text("SELECT id FROM roles WHERE name = 'platform_admin' AND tenant_id IS NULL")
        )
    me = f"/api/v1/admin/users/{company.users['admin'].id}"
    employee = f"/api/v1/admin/users/{company.users['employee'].id}"
    platform = f"/api/v1/admin/users/{company.users['platform'].id}"
    refused = [
        await browser.patch(me, json={"clearance_level": 3}),
        await browser.patch(me, json={"role_ids": [str(platform_role)]}),
        await browser.patch(employee, json={"role_ids": [str(platform_role)]}),
        await browser.patch(employee, json={"clearance_level": 3}),
        await browser.patch(platform, json={"status": "disabled"}),
        await browser.delete(platform),
        await browser.delete(f"{platform}/sessions"),
        await browser.get("/api/v1/admin/tenants"),
        await browser.patch("/api/v1/admin/quotas", json={"max_users": 1000}),
        await browser.post(
            "/api/v1/admin/roles", json={"name": "x", "permissions": ["audit.view_content"]}
        ),
    ]
    assert [r.status_code for r in refused] == [403] * 10
    # Auditors can still be appointed, and ordinary changes still work.
    async with roles.platform.connect() as conn:
        auditor = await conn.scalar(
            text("SELECT id FROM roles WHERE name = 'auditor' AND tenant_id IS NULL")
        )
    appointed = await browser.patch(employee, json={"role_ids": [str(auditor)]})
    assert appointed.status_code == 200, appointed.text
    ok = await browser.patch(employee, json={"clearance_level": 2})
    assert ok.status_code == 200 and ok.json()["clearance_level"] == 2


async def test_permission_changes_apply_to_live_sessions(
    browser: Browser, second: Browser, company: Company
) -> None:
    await admin_in(browser, company)
    await second.sign_in(company, "employee")
    employee = f"/api/v1/admin/users/{company.users['employee'].id}"
    assert (
        await browser.patch(employee, json={"role_ids": [str(company.role_id)]})
    ).status_code == 200
    assert (await second.get("/api/v1/users/me")).json()["permissions"] == []
    await browser.patch(employee, json={"status": "disabled"})
    assert (await second.get("/api/v1/users/me")).status_code == 401


async def test_every_admin_change_is_audited(
    browser: Browser, company: Company, roles: Roles, outbox: list[EmailMessage]
) -> None:
    await admin_in(browser, company)
    condition = {"attr": "resource.classification", "op": "<=", "value": 1}
    cases: list[tuple[str, str, dict[str, Any]]] = [
        ("users", "user", {"email": "new@x.example", "display_name": "New"}),
        ("roles", "role", {"name": "r2", "permissions": ["search.use"]}),
        ("departments", "department", {"name": "Ops", "code": "OPS"}),
        ("groups", "group", {"name": "g2"}),
        (
            "policies",
            "policy",
            {"name": "p", "effect": "deny", "resource_type": "document", "condition": condition},
        ),
    ]
    for plural, kind, body in cases:
        created = await browser.post(f"/api/v1/admin/{plural}", json=body)
        assert created.status_code == 201, created.text
        url = f"/api/v1/admin/{plural}/{created.json()['id']}"
        changes = {"display_name": "Renamed"} if kind == "user" else body
        assert (await browser.patch(url, json=changes)).status_code == 200
        assert (await browser.delete(url)).status_code == 204
        for verb in ("create", "update", "delete"):
            assert len(await audit_rows(roles, company, f"{kind}.{verb}")) == 1, f"{kind}.{verb}"
    assert (
        await browser.post(
            "/api/v1/admin/policies",
            json={
                "name": "bad",
                "effect": "allow",
                "resource_type": "document",
                "condition": {"attr": "resource.secret", "op": "==", "value": 1},
            },
        )
    ).status_code == 422
    events = (await browser.get("/api/v1/admin/audit-logs?limit=5")).json()
    assert len(events["items"]) == 5 and events["next_cursor"]
    rest = await browser.get("/api/v1/admin/audit-logs", params={"cursor": events["next_cursor"]})
    assert not {e["id"] for e in events["items"]} & {e["id"] for e in rest.json()["items"]}


async def test_platform_admin_manages_tenants(browser: Browser, company: Company) -> None:
    await admin_in(browser, company, "platform")
    slug = f"n-{uuid.uuid4().hex[:8]}"
    created = await browser.post("/api/v1/admin/tenants", json={"slug": slug, "name": "N"})
    assert created.status_code == 201, created.text
    url = f"/api/v1/admin/tenants/{created.json()['id']}"
    assert (await browser.delete(url)).status_code == 204
    assert (await browser.get(url)).json()["status"] == "suspended"


async def test_database_refuses_tenant_functions_without_platform_role(
    company: Company, roles: Roles
) -> None:
    from sqlalchemy.exc import DBAPIError

    from app.core.db import tenant_session

    with pytest.raises(DBAPIError, match="platform administrator required"):
        async with tenant_session(
            roles.app_sessions, company.tenant_id, company.users["admin"].id
        ) as db:
            await db.execute(text("SELECT * FROM platform_list_tenants()"))


async def test_no_cross_tenant_access_by_id(
    browser: Browser, company: Company, other: Company, second: Browser, roles: Roles
) -> None:
    """Every implemented {id} route, with another company's ids."""
    await second.sign_in(other, "employee")
    foreign_session = (await second.get("/api/v1/auth/sessions")).json()[0]["id"]
    await admin_in(browser, company, "platform")
    condition = {"attr": "resource.classification", "op": "<=", "value": 1}
    policy_body = {
        "name": "p",
        "effect": "deny",
        "resource_type": "document",
        "condition": condition,
    }
    async with async_sessionmaker(roles.platform)() as db, db.begin():
        from app.models.identity import AccessPolicy

        foreign_policy = AccessPolicy(tenant_id=other.tenant_id, **policy_body)
        db.add(foreign_policy)
        await db.flush()
        policy_id = foreign_policy.id

    victim = other.users["employee"].id
    targets: list[tuple[str, uuid.UUID | str, dict[str, Any]]] = [
        ("users", victim, {"display_name": "stolen"}),
        ("roles", other.role_id, {"name": "stolen", "permissions": []}),
        ("departments", other.department_id, {"name": "stolen", "code": "S"}),
        ("groups", other.group_id, {"name": "stolen"}),
        ("policies", policy_id, policy_body),
    ]
    for plural, identifier, body in targets:
        url = f"/api/v1/admin/{plural}/{identifier}"
        for response in (
            await browser.get(url),
            await browser.patch(url, json=body),
            await browser.delete(url),
        ):
            assert response.status_code == 404, f"{response.request.method} {url}: {response.text}"
    assert (await browser.delete(f"/api/v1/admin/users/{victim}/sessions")).status_code == 404
    assert (await browser.delete(f"/api/v1/auth/sessions/{foreign_session}")).status_code == 404

    # Foreign ids inside request bodies are refused as well.
    mine = f"/api/v1/admin/users/{company.users['employee'].id}"
    for response in (
        await browser.patch(mine, json={"department_id": str(other.department_id)}),
        await browser.patch(mine, json={"role_ids": [str(other.role_id)]}),
        await browser.post("/api/v1/admin/groups", json={"name": "x", "member_ids": [str(victim)]}),
        await browser.post(
            "/api/v1/admin/departments",
            json={"name": "x", "code": "X", "parent_id": str(other.department_id)},
        ),
    ):
        assert response.status_code == 422, response.text

    listed = (await browser.get("/api/v1/admin/users?limit=100")).json()["items"]
    assert {u["id"] for u in listed} == {str(u.id) for u in company.users.values()}
    assert (await second.get("/api/v1/users/me")).json()["display_name"] == "employee"


async def test_a_tenant_quota_limits_all_its_users_together(
    browser: Browser, company: Company, roles: Roles
) -> None:
    from app.models.identity import TenantQuota

    async with async_sessionmaker(roles.platform)() as db, db.begin():
        db.add(TenantQuota(tenant_id=company.tenant_id, requests_per_minute=3))
    await browser.sign_in(company, "employee")
    statuses = [(await browser.get("/api/v1/users/me")).status_code for _ in range(5)]
    assert statuses[:3] == [200, 200, 200]
    assert 429 in statuses[3:]


async def test_a_route_without_a_rule_is_refused(
    browser: Browser, company: Company, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api import deps

    await browser.sign_in(company, "employee")

    def unknown(method: str, path: str) -> str | None:
        raise LookupError(path)

    monkeypatch.setattr(deps, "permission_for", unknown)
    assert (await browser.get("/api/v1/documents")).status_code == 403


async def test_mfa_can_be_turned_off_with_a_current_code(
    browser: Browser, company: Company
) -> None:
    await browser.sign_in(company, "employee")
    assert (await browser.get("/api/v1/users/me")).json()["mfa_enabled"] is False
    totp, _ = await browser.enroll()
    assert (
        await browser.post("/api/v1/auth/mfa/verify", json={"code": totp.now()})
    ).status_code == 200
    assert (await browser.get("/api/v1/users/me")).json()["mfa_enabled"] is True
    wrong = await browser.post("/api/v1/auth/mfa/disable", json={"code": "000000"})
    assert wrong.status_code == 401
    # The code just used for verify is spent; wait for the next step's code.
    off = await browser.post("/api/v1/auth/mfa/disable", json={"code": totp.at(time.time() + 30)})
    assert off.status_code == 204, off.text
    assert (await browser.get("/api/v1/users/me")).json()["mfa_enabled"] is False


async def test_mfa_stays_on_where_a_role_needs_it(browser: Browser, company: Company) -> None:
    await browser.sign_in(company, "platform")
    totp, _ = await browser.enroll()
    assert (
        await browser.post("/api/v1/auth/mfa/verify", json={"code": totp.now()})
    ).status_code == 200
    refused = await browser.post(
        "/api/v1/auth/mfa/disable", json={"code": totp.at(time.time() + 30)}
    )
    assert refused.status_code == 403
