import json
import time
import uuid
from typing import Any

import jwt
import pyotp
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from app.api import deps
from app.core.config import OidcProvider, Settings
from app.domain import policy
from app.main import create_app
from app.security import passwords, tokens
from app.services.audit import truncate_ip
from app.services.oidc import verify_id_token
from app.services.permissions import parse_rules

RESOURCE = {"classification": 2, "department_id": None, "document_type": "payroll", "tags": ["x"]}
SUBJECT = {"clearance": 1, "department_id": uuid.uuid4(), "user_id": uuid.uuid4()}


def cond(attr: str, op: str, value: Any = None) -> dict[str, Any]:
    return {"attr": f"resource.{attr}", "op": op} | ({} if value is None else {"value": value})


UNKNOWN = cond("department_id", "==", {"attr": "subject.department_id"})
TRUE = cond("document_type", "==", "payroll")
FALSE = cond("classification", "<=", {"attr": "subject.clearance"})


@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        (TRUE, True),
        (FALSE, False),
        (UNKNOWN, None),
        ({"not": UNKNOWN}, None),
        ({"all": [TRUE, UNKNOWN]}, None),
        ({"all": [FALSE, UNKNOWN]}, False),
        ({"any": [TRUE, UNKNOWN]}, True),
        ({"any": [FALSE, UNKNOWN]}, None),
        (cond("department_id", "is_null"), True),
        (cond("tags", "intersects", ["x", "y"]), True),
    ],
)
def test_policy_logic(condition: dict[str, Any], expected: bool | None) -> None:
    assert policy.evaluate(policy.parse(condition), RESOURCE, SUBJECT) is expected


@pytest.mark.parametrize(
    "condition",
    [
        "resource.classification < 3",
        {},
        {"all": []},
        {"attr": "resource.__class__", "op": "==", "value": 1},
        {"attr": "subject.clearance", "op": "==", "value": 1},
        cond("classification", "matches", 1),
        cond("classification", "==", "1"),
        cond("classification", "==", True),
        cond("document_type", "in", "payroll"),
        cond("owner_id", "==", "not-a-uuid"),
        cond("department_id", "==", {"attr": "subject.clearance"}),
        {"not": {"not": {"not": {"not": {"not": {"not": {"not": TRUE}}}}}}},
    ],
)
def test_invalid_policies_are_rejected(condition: Any) -> None:
    with pytest.raises(policy.InvalidPolicy):
        policy.parse(condition)


def test_broken_stored_policies_fail_closed() -> None:
    rules = parse_rules([("deny", {"bad": 1}), ("allow", {"bad": 1})])
    assert rules.deny == (None,) and rules.allow == (None,)


async def test_passwords() -> None:
    stored = await passwords.hash_password("correct-horse-battery")
    assert stored.startswith("$argon2id$")
    assert await passwords.verify_password(stored, "correct-horse-battery")
    assert not await passwords.verify_password(stored, "wrong")
    assert not await passwords.verify_password(None, "no-such-account")
    assert not await passwords.verify_password("garbage", "x")
    for weak in ("short", "x" * 129, "aaaaaaaaaaaaaaa", "my-alice-password"):
        with pytest.raises(passwords.WeakPassword):
            await passwords.check_policy(weak, "alice@x.example", check_breached=False)


def test_totp_accepts_each_step_once() -> None:
    secret, now = pyotp.random_base32(), 1_000_000.0
    code = pyotp.TOTP(secret).at(int(now))
    step = tokens.totp_step(secret, code, now, None)
    assert step is not None
    assert tokens.totp_step(secret, code, now, step) is None
    assert tokens.totp_step(secret, code, now + 300, None) is None


def test_tokens() -> None:
    tenant = uuid.uuid4()
    token = tokens.new_token(tenant)
    assert tokens.tenant_of(token) == tenant
    for junk in ("", "abc", "zz" * 16 + ".x", token + "a" * 300):
        assert tokens.tenant_of(junk) is None
    assert tokens.decrypt("k", tokens.encrypt("k", "secret")) == "secret"
    assert "secret" not in tokens.encrypt("k", "secret")


def test_ip_addresses_are_truncated() -> None:
    assert truncate_ip("203.0.113.77") == "203.0.113.0"
    assert truncate_ip("2001:db8:1234:5678::1") == "2001:db8:1234::"
    assert truncate_ip("testclient") is None


def test_production_refuses_development_secrets() -> None:
    with pytest.raises(ValueError, match="EAP_SECRET_KEY"):
        Settings(environment="prod")
    assert Settings(environment="prod", secret_key="x" * 40).secure_cookies


def test_every_route_is_public_or_has_a_rule() -> None:
    spec = create_app(Settings(environment="test")).openapi()
    for path, operations in spec["paths"].items():
        if not path.startswith("/api/v1"):
            continue
        short = path.removeprefix("/api/v1")
        for method in operations:
            if not deps.is_listed(method.upper(), short, deps.PUBLIC):
                deps.permission_for(method.upper(), short)  # raises if unlisted


def test_admin_routes_never_open_to_every_user() -> None:
    spec = create_app(Settings(environment="test")).openapi()
    for path, operations in spec["paths"].items():
        if path.startswith("/api/v1/admin/"):
            for method in operations:
                assert deps.permission_for(method.upper(), path.removeprefix("/api/v1"))


# --- OpenID Connect ------------------------------------------------------------------

PROVIDER = OidcProvider(
    tenant_slug="acme",
    issuer="https://idp.example",
    client_id="eap",
    client_secret="s",  # noqa: S106
)
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
JWKS = {"keys": [json.loads(RSAAlgorithm.to_jwk(KEY.public_key())) | {"kid": "1"}]}


def claims(**changes: Any) -> dict[str, Any]:
    now = int(time.time())
    return {
        "iss": PROVIDER.issuer,
        "aud": "eap",
        "sub": "u1",
        "iat": now,
        "exp": now + 60,
        "nonce": "n",
    } | changes


def sign(payload: dict[str, Any], key: Any = KEY, algorithm: str = "RS256") -> str:
    return jwt.encode(payload, key, algorithm=algorithm, headers={"kid": "1"})


def test_valid_id_token() -> None:
    assert verify_id_token(sign(claims()), JWKS, PROVIDER, "n")["sub"] == "u1"


@pytest.mark.parametrize(
    "token",
    [
        sign(claims(), key=None, algorithm="none"),
        sign(claims(), key="shared-secret-of-sufficient-length-0000", algorithm="HS256"),
        sign(claims(), key=rsa.generate_private_key(public_exponent=65537, key_size=2048)),
        sign(claims())[:-6] + "AAAAAA",
        sign(claims(iss="https://other.example")),
        sign(claims(aud="another-app")),
        sign(claims(exp=int(time.time()) - 120)),
        sign(claims(nonce="replayed")),
    ],
    ids=["unsigned", "hmac", "wrong-key", "tampered", "issuer", "audience", "expired", "nonce"],
)
def test_forged_id_tokens_are_rejected(token: str) -> None:
    with pytest.raises(jwt.PyJWTError):
        verify_id_token(token, JWKS, PROVIDER, "n")
