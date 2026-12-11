"""Opaque tokens, CSRF values, encryption of MFA secrets and TOTP."""

import base64
import hashlib
import hmac
import secrets
from uuid import UUID

import pyotp
from cryptography.fernet import Fernet

TOTP_STEP = 30


def new_token(tenant_id: UUID) -> str:
    """The tenant prefix lets the row be found under row-level security."""
    return f"{tenant_id.hex}.{secrets.token_urlsafe(32)}"


def tenant_of(token: str) -> UUID | None:
    prefix, _, secret = token.partition(".")
    if len(prefix) != 32 or not secret or len(token) > 200:
        return None
    try:
        return UUID(hex=prefix)
    except ValueError:
        return None


def digest(token: str) -> str:
    # Tokens carry 256 bits of randomness, so a fast hash is sufficient.
    return hashlib.sha256(token.encode()).hexdigest()


def csrf_for(secret_key: str, session_token: str) -> str:
    return hmac.new(secret_key.encode(), f"csrf:{session_token}".encode(), "sha256").hexdigest()


def _fernet(secret_key: str) -> Fernet:
    key = hashlib.sha256(f"mfa:{secret_key}".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(secret_key: str, value: str) -> str:
    return _fernet(secret_key).encrypt(value.encode()).decode()


def decrypt(secret_key: str, value: str) -> str:
    return _fernet(secret_key).decrypt(value.encode()).decode()


def totp_step(secret: str, code: str, now: float, last_step: int | None) -> int | None:
    """The time step the code belongs to, or None. A used step is never accepted again."""
    totp = pyotp.TOTP(secret)
    current = int(now // TOTP_STEP)
    for step in (current - 1, current, current + 1):
        if hmac.compare_digest(totp.at(step * TOTP_STEP), code):
            return step if last_step is None or step > last_step else None
    return None


def recovery_codes() -> list[str]:
    return [f"{secrets.token_hex(4)}-{secrets.token_hex(4)}" for _ in range(10)]
