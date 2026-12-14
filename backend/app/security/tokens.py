"""Opaque tokens, TOTP and recovery codes. Keyed operations live in app.security.keys."""

import hashlib
import hmac
import secrets
from uuid import UUID

import pyotp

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
