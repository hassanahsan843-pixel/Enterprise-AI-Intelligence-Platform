"""Lanes, breakers, request-ID propagation and narrowing filters."""

import datetime as dt
import uuid

import httpx
import pytest
import structlog
from fastapi import HTTPException

from app.ai.retrieval.types import Filters
from app.core import reliability
from app.core.reliability import Breaker, BreakerOpen, Lane
from app.services import library


@pytest.fixture(autouse=True)
def fresh() -> None:
    reliability.reset()
    structlog.contextvars.clear_contextvars()


def test_a_full_lane_refuses_with_retry_after() -> None:
    lane = Lane("answers")
    first, second = lane.take(2), lane.take(2)
    with pytest.raises(HTTPException) as refused:
        lane.take(2)
    assert refused.value.status_code == 503 and refused.value.headers == {"Retry-After": "5"}
    first()
    first()  # releasing twice frees one slot only
    assert lane.active == 1
    lane.take(2)
    second()
    assert lane.active == 1
    assert Lane("x").take(0) is not None  # 0 means no limit


def test_breaker_opens_then_lets_one_trial_through() -> None:
    breaker = Breaker("model-server", threshold=3, cooldown=10)
    for _ in range(2):
        breaker.record(False, now=0)
    assert breaker.allow(now=1)
    breaker.record(False, now=1)
    assert not breaker.allow(now=5)
    assert breaker.allow(now=11)  # half-open: one trial
    assert not breaker.allow(now=11.5)  # and only one
    breaker.record(False, now=12)  # the trial failed: open again
    assert not breaker.allow(now=20)
    assert breaker.allow(now=22)
    breaker.record(True)
    assert breaker.allow() and breaker.failures == 0


async def test_guarded_counts_server_failures_but_not_client_errors() -> None:
    def status(code: int) -> httpx.HTTPStatusError:
        request = httpx.Request("POST", "http://m/embed")
        return httpx.HTTPStatusError(
            "x", request=request, response=httpx.Response(code, request=request)
        )

    for _ in range(10):
        with pytest.raises(httpx.HTTPStatusError):
            async with reliability.guarded("m"):
                raise status(400)
    assert reliability.breaker("m").allow()
    for error in (
        status(503),
        httpx.ConnectError("down"),
        status(500),
        status(502),
        httpx.ReadTimeout("slow"),
    ):
        with pytest.raises(httpx.HTTPError):
            async with reliability.guarded("m"):
                raise error
    with pytest.raises(BreakerOpen):
        async with reliability.guarded("m"):
            pass
    with pytest.raises(ValueError):  # not the dependency's fault: not counted
        async with reliability.guarded("other"):
            raise ValueError
    assert reliability.breaker("other").failures == 0


def test_request_ids_travel_in_headers_and_payloads() -> None:
    assert reliability.trace_headers() == {} and reliability.trace_payload() == {}
    structlog.contextvars.bind_contextvars(request_id="abc123")
    assert reliability.trace_headers() == {"X-Request-ID": "abc123"}
    assert reliability.trace_payload() == {"request_id": "abc123"}


def test_narrowing_never_widens() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    day = dt.date(2026, 1, 1)
    assert library.narrow(Filters(document_ids=(a, b)), Filters(document_ids=(b,))) == Filters(
        document_ids=(b,)
    )
    assert library.narrow(Filters(document_types=("policy",)), Filters()) == Filters(
        document_types=("policy",)
    )
    # Disjoint choices match nothing; they must not turn into "no restriction".
    assert library.narrow(Filters(document_ids=(a,)), Filters(document_ids=(b,))) is None
    assert library.narrow(Filters(date_from=day), Filters(date_to=day - dt.timedelta(1))) is None
    both = library.narrow(Filters(date_from=day), Filters(date_from=day + dt.timedelta(5)))
    assert both is not None and both.date_from == day + dt.timedelta(5)


def test_an_unreachable_dependency_answers_503_not_500() -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from redis.exceptions import ConnectionError as RedisDown

    from app.core.errors import register_error_handlers

    app = FastAPI()
    register_error_handlers(app)

    @app.get("/redis")
    async def redis_down() -> None:
        raise RedisDown("gone")

    @app.get("/breaker")
    async def breaker_open() -> None:
        raise BreakerOpen("model-server")

    client = TestClient(app)
    for path in ("/redis", "/breaker"):
        response = client.get(path)
        assert response.status_code == 503 and response.headers["Retry-After"] == "10"
        assert response.headers["content-type"] == "application/problem+json"
