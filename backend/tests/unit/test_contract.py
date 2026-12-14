"""The planned API surface exists, and unimplemented routes still validate input."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app

CRUD = ("users", "roles", "departments", "groups", "policies", "tenants")

PLANNED = """
POST /auth/login | POST /auth/logout | POST /auth/refresh | POST /auth/mfa/verify
POST /auth/mfa/enroll | POST /auth/mfa/disable | POST /auth/password/forgot
POST /auth/password/reset
GET /auth/oidc/{}/login | GET /auth/oidc/{}/callback | GET /auth/sessions
DELETE /auth/sessions/{} | GET /users/me | PATCH /users/me/preferences
GET /admin/settings | PATCH /admin/settings | GET /admin/quotas | PATCH /admin/quotas
POST /documents | GET /documents | GET /documents/{} | PATCH /documents/{}
PUT /documents/{}/acl | POST /documents/{}/versions | GET /documents/{}/status
GET /documents/{}/versions | GET /documents/{}/preview | GET /documents/{}/download
DELETE /documents/{} | POST /documents/{}/reprocess
GET /admin/connectors | POST /admin/connectors | POST /admin/connectors/{}/sync
GET /admin/pipelines/jobs | POST /admin/pipelines/jobs/{}/retry | GET /admin/pipelines/stats
POST /search
POST /chat/conversations | GET /chat/conversations | PATCH /chat/conversations/{}
DELETE /chat/conversations/{} | GET /chat/conversations/{}/messages | POST /chat/stream
POST /chat/messages/{}/cancel | POST /chat/messages/{}/regenerate | GET /chat/messages/{}
GET /chat/messages/{}/events | GET /chat/messages/{}/trace | POST /chat/conversations/{}/share
POST /feedback
GET /workspaces | POST /workspaces | GET /saved-prompts | POST /saved-prompts
GET /bookmarks | POST /bookmarks | POST /exports | GET /exports/{}
GET /admin/models | POST /admin/models | GET /admin/prompts | POST /admin/prompts
POST /admin/prompts/{}/versions/{}/activate
GET /admin/evaluations/datasets | POST /admin/evaluations/datasets
POST /admin/evaluations/run | GET /admin/evaluations/runs | GET /admin/evaluations/runs/{}
GET /admin/evaluations/compare
POST /workflows | GET /workflows/{} | GET /workflows/{}/stream | POST /workflows/{}/cancel
GET /approvals | POST /approvals/{}/decision
GET /admin/metrics/overview | GET /admin/metrics/cost | GET /admin/metrics/quality
GET /admin/audit-logs | GET /admin/security/events
"""


def _normalize(path: str) -> str:
    return "/".join("{}" if part.startswith("{") else part for part in path.split("/"))


def test_planned_endpoints_exist() -> None:
    spec = create_app(Settings(environment="test")).openapi()
    actual = {
        (method.upper(), _normalize(path.removeprefix("/api/v1")))
        for path, operations in spec["paths"].items()
        if path.startswith("/api/v1")
        for method in operations
    }
    planned = {tuple(entry.split()) for entry in PLANNED.replace("\n", "|").split("|") if entry}
    planned |= {("GET", f"/admin/{name}") for name in CRUD}
    planned |= {("POST", f"/admin/{name}") for name in CRUD}
    assert planned - actual == set()


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app(Settings(environment="test"))) as test_client:
        yield test_client


def test_protected_route_returns_problem_401(client: TestClient) -> None:
    response = client.get("/api/v1/documents")
    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"


def test_unknown_request_fields_are_rejected(client: TestClient) -> None:
    body = {"tenant_slug": "acme", "email": "a@acme.example", "password": "p", "is_admin": True}
    assert client.post("/api/v1/auth/login", json=body).status_code == 422


def test_validation_errors_do_not_echo_secrets(client: TestClient) -> None:
    body = {"token": "t", "new_password": "hunter2"}
    response = client.post("/api/v1/auth/password/reset", json=body)
    assert response.status_code == 422
    assert "hunter2" not in response.text


def test_response_schemas_expose_no_secrets() -> None:
    schemas = create_app(Settings(environment="test")).openapi()["components"]["schemas"]
    for name, schema in schemas.items():
        if name.endswith("Out"):
            assert not {"password_hash", "refresh_token_hash", "key_hash"} & set(
                schema.get("properties", {})
            ), name
