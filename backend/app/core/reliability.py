"""Staying up under load and through a failing dependency.

- Lanes bound how much expensive work one process takes on at once (answers being written,
  searches). Past the bound a request is refused at once with 503 and Retry-After, instead
  of queueing until every caller times out.
- Breakers stop calling a dependency (the model server, the parser) after repeated
  failures, for a cool-down; then one trial call decides whether it is back. Callers get a
  fast error they already handle: ingestion stages retry later, search skips reranking.
- The request ID travels to every service a request calls and into the queued work it
  starts, so one ID finds a request's lines in every log.
"""

import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import httpx
import structlog
from fastapi import HTTPException
from prometheus_client import Counter, Gauge

IN_FLIGHT = Gauge("eap_lane_in_flight", "Work in progress per lane", ["lane"])
SHED = Counter("eap_lane_rejected_total", "Requests refused because a lane was full", ["lane"])
OPEN = Gauge("eap_circuit_open", "1 while a dependency's breaker is open", ["dependency"])
TRIPS = Counter("eap_circuit_trips_total", "Times a breaker opened", ["dependency"])

log = structlog.get_logger()


class BreakerOpen(RuntimeError):
    """The dependency failed repeatedly and is being left alone for a while."""


@dataclass
class Lane:
    name: str
    active: int = 0

    def take(self, limit: int, retry_after: int = 5) -> Callable[[], None]:
        """Claim a slot, or refuse with 503. Call the returned function exactly once."""
        if limit > 0 and self.active >= limit:
            SHED.labels(self.name).inc()
            raise HTTPException(
                503,
                "The service is busy. Try again in a few seconds.",
                headers={"Retry-After": str(retry_after)},
            )
        self.active += 1
        IN_FLIGHT.labels(self.name).set(self.active)
        released = False

        def release() -> None:
            nonlocal released
            if not released:
                released = True
                self.active -= 1
                IN_FLIGHT.labels(self.name).set(self.active)

        return release


@dataclass
class Breaker:
    name: str
    threshold: int = 5
    cooldown: float = 30.0
    failures: int = 0
    opened_at: float | None = None
    trial: bool = field(default=False)

    def allow(self, now: float | None = None) -> bool:
        if self.opened_at is None:
            return True
        now = time.monotonic() if now is None else now
        if now - self.opened_at >= self.cooldown and not self.trial:
            self.trial = True  # half-open: let one call through to test the water
            return True
        return False

    def check(self) -> None:
        if not self.allow():
            raise BreakerOpen(f"{self.name} is failing; calls are paused")

    def record(self, ok: bool, now: float | None = None) -> None:
        if ok:
            if self.opened_at is not None:
                log.info("circuit_closed", dependency=self.name)
            self.failures, self.opened_at, self.trial = 0, None, False
            OPEN.labels(self.name).set(0)
            return
        self.failures += 1
        if self.trial or self.failures >= self.threshold:
            if self.opened_at is None or self.trial:
                TRIPS.labels(self.name).inc()
                log.warning("circuit_opened", dependency=self.name, failures=self.failures)
            self.opened_at = time.monotonic() if now is None else now
            self.trial = False
            OPEN.labels(self.name).set(1)


_LANES: dict[str, Lane] = {}
_BREAKERS: dict[str, Breaker] = {}


def lane(name: str) -> Lane:
    return _LANES.setdefault(name, Lane(name))


def breaker(name: str) -> Breaker:
    return _BREAKERS.setdefault(name, Breaker(name))


def reset() -> None:
    """Forget all state (tests)."""
    _LANES.clear()
    _BREAKERS.clear()


def request_id() -> str | None:
    value = structlog.contextvars.get_contextvars().get("request_id")
    return str(value) if value else None


def trace_payload() -> dict[str, str]:
    """Kept in an outbox event's payload, so the queued work logs under the same ID."""
    found = request_id()
    return {"request_id": found} if found else {}


def trace_headers() -> dict[str, str]:
    """Headers that carry this request's ID to another service."""
    found = request_id()
    return {"X-Request-ID": found} if found else {}


@asynccontextmanager
async def guarded(name: str) -> AsyncIterator[None]:
    """Run an HTTP call to a dependency behind its breaker. Connection errors and 5xx
    answers count as failures; a 4xx is the caller's problem and proves the service is up."""
    found = breaker(name)
    found.check()
    try:
        yield
    except httpx.HTTPStatusError as exc:
        found.record(exc.response.status_code < 500)
        raise
    except httpx.TransportError:
        found.record(False)
        raise
    found.record(True)
