from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


@pytest.fixture
def client() -> Iterator[TestClient]:
    app = create_app(Settings(environment="test", readiness_timeout_seconds=0.5))
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


async def _ok() -> None:
    return None


async def _fail() -> None:
    raise ConnectionError("secret-host:5432 refused")


def _stub(client: TestClient, **overrides: object) -> None:
    resources = client.app.state.resources  # type: ignore[attr-defined]
    for name in ("postgres", "redis", "rabbitmq", "storage"):
        setattr(resources, f"check_{name}", overrides.get(name, _ok))


def test_healthz(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["X-Request-ID"]


def test_readyz_all_ok(client: TestClient) -> None:
    _stub(client)
    response = client.get("/readyz")
    assert response.status_code == 200
    assert set(response.json()["checks"].values()) == {"ok"}


def test_readyz_reports_failed_dependency_without_details(client: TestClient) -> None:
    _stub(client, postgres=_fail)
    response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json()["checks"]["postgres"] == "error"
    assert "secret-host" not in response.text


@pytest.mark.parametrize(("supplied", "echoed"), [("abc-123", True), ("bad id!{}", False)])
def test_request_id_is_validated(client: TestClient, supplied: str, echoed: bool) -> None:
    response = client.get("/healthz", headers={"X-Request-ID": supplied})
    assert (response.headers["X-Request-ID"] == supplied) is echoed


def test_not_found_is_problem_details(client: TestClient) -> None:
    response = client.get("/nope")
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["request_id"] == response.headers["X-Request-ID"]


def test_unhandled_error_hides_internals(client: TestClient) -> None:
    @client.app.get("/boom")  # type: ignore[attr-defined]
    async def boom() -> None:
        raise RuntimeError("internal detail")

    response = client.get("/boom")
    assert response.status_code == 500
    assert response.headers["content-type"] == "application/problem+json"
    assert "internal detail" not in response.text


def test_metrics(client: TestClient) -> None:
    client.get("/healthz")
    assert "http_requests_total" in client.get("/metrics").text
