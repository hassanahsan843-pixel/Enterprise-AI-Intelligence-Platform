"""Redis counters for rate limits and account lockout."""

import hashlib

from fastapi import HTTPException
from redis.asyncio import Redis

MAX_LOCK_SECONDS = 900


def _key(kind: str, *parts: str) -> str:
    digest = hashlib.sha256("|".join(parts).encode()).hexdigest()
    return f"{kind}:{digest}"


def _too_many(retry_after: int) -> HTTPException:
    return HTTPException(429, "Too many requests", headers={"Retry-After": str(retry_after)})


async def hit(
    redis: Redis, kind: str, parts: tuple[str, ...], limit: int, window: int = 60
) -> None:
    """Count one event; raise 429 once more than `limit` happen within the window."""
    key = _key(kind, *parts)
    count = await redis.incr(key)
    if count == 1:
        await redis.expire(key, window)
    if count > limit:
        raise _too_many(max(await redis.ttl(key), 1))


async def check_locked(redis: Redis, *parts: str) -> None:
    remaining = await redis.ttl(_key("lock", *parts))
    if remaining > 0:
        raise _too_many(remaining)


async def record_failure(redis: Redis, threshold: int, *parts: str) -> None:
    """After `threshold` failures in 15 minutes, lock with a doubling delay."""
    key = _key("fail", *parts)
    count = await redis.incr(key)
    await redis.expire(key, MAX_LOCK_SECONDS)
    if count >= threshold:
        seconds = min(60 * 2 ** min(count - threshold, 10), MAX_LOCK_SECONDS)
        await redis.set(_key("lock", *parts), 1, ex=seconds)


async def clear_failures(redis: Redis, *parts: str) -> None:
    await redis.delete(_key("fail", *parts), _key("lock", *parts))
