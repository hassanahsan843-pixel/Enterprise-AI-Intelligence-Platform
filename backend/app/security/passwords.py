"""Argon2id password hashing and the password policy."""

import asyncio
import hashlib

import httpx
from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError

_hasher = PasswordHasher(time_cost=3, memory_cost=64 * 1024, parallelism=4)
# Verified when the account does not exist, so both paths take the same time.
_DUMMY = _hasher.hash("no-such-account")
_slots = asyncio.Semaphore(8)  # bounds memory: each hash needs 64 MiB
MIN_LENGTH = 12
MAX_LENGTH = 128


class WeakPassword(ValueError):
    pass


async def hash_password(password: str) -> str:
    async with _slots:
        return await asyncio.to_thread(_hasher.hash, password)


def _verify(stored: str, password: str) -> bool:
    try:
        return _hasher.verify(stored, password)
    except (Argon2Error, InvalidHashError):
        return False


async def verify_password(stored: str | None, password: str) -> bool:
    async with _slots:
        matched = await asyncio.to_thread(_verify, stored or _DUMMY, password)
    return matched and stored is not None


async def check_policy(password: str, email: str, check_breached: bool) -> None:
    if not MIN_LENGTH <= len(password) <= MAX_LENGTH:
        raise WeakPassword(f"Password must be {MIN_LENGTH} to {MAX_LENGTH} characters")
    if email.split("@")[0].lower() in password.lower() or len(set(password)) < 5:
        raise WeakPassword("Password is too easy to guess")
    if check_breached and await _is_breached(password):
        raise WeakPassword("This password appears in known data breaches")


async def _is_breached(password: str) -> bool:
    """k-anonymity lookup: only the first five characters of the hash leave the server."""
    digest = hashlib.sha1(password.encode(), usedforsecurity=False).hexdigest().upper()
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            response = await client.get(f"https://api.pwnedpasswords.com/range/{digest[:5]}")
            response.raise_for_status()
    except httpx.HTTPError:
        return False  # the check is advisory; length rules still apply
    return any(line.split(":")[0] == digest[5:] for line in response.text.splitlines())
