"""Attacks the whole API surface. New routes are picked up automatically."""

# ruff: noqa: F811  (pytest fixtures are imported and then named as parameters)

import re
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from app.ai import llm
from app.core.db import tenant_session
from app.core.resources import Resources
from app.services import models
from tests import files
from tests.integration.test_auth_api import Browser, Company
from tests.integration.test_ingestion_pipeline import (  # noqa: F401  (fixtures)
    admin,
    app,
    company,
    drain,
    employee,
    other,
    res,
    upload,
)

# Path parameter -> a statement finding one such row of the victim's tenant.
IDS = {
    "document_id": "SELECT id FROM documents",
    "conversation_id": "SELECT id FROM conversations",
    "message_id": "SELECT id FROM messages WHERE role = 'assistant'",
    "workflow_id": "SELECT id FROM workflow_runs",
    "user_id": "SELECT id FROM users",
    "role_id": "SELECT id FROM roles WHERE tenant_id IS NOT NULL",
    "department_id": "SELECT id FROM departments",
    "group_id": "SELECT id FROM groups",
    "policy_id": "SELECT id FROM access_policies",
    "model_id": "SELECT id FROM model_registry WHERE tenant_id IS NOT NULL",
    "job_id": "SELECT id FROM document_jobs",
    "session_id": "SELECT id FROM sessions",
    "approval_id": "SELECT id FROM approvals",
}

# Planted in the victim's document. Letters outside hex, so a random request id can never
# contain it by chance (a bare "4711" once did).
SECRET = "QUOKKA-4711-ZEBRA"  # noqa: S105  (test data, not a credential)


@pytest.fixture
async def victim(
    tmp_path: Path,
    admin: Browser,
    res: Resources,
    company: Company,
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, str]:
    """A tenant with at least one of everything, and the ids an attacker might learn."""
    models._FAILURES.clear()
    res.llm = llm.FakeLLM()
    res.settings.similarity_threshold = -1.0
    secret = files.text(tmp_path / "s.txt", f"The vault code is {SECRET}.")
    assert (await upload(admin, secret, title="Vault", acl="tenant")).status_code == 202
    await drain(res, monkeypatch)
    thread = (await admin.post("/api/v1/chat/conversations", json={})).json()["id"]
    body = {"conversation_id": thread, "content": "vault code?", "client_message_id": "1"}
    assert (await admin.post("/api/v1/chat/stream", json=body)).status_code == 200
    departments = {"name": "Vaults", "code": "VLT"}
    assert (await admin.post("/api/v1/admin/departments", json=departments)).status_code == 201
    assert (await admin.post("/api/v1/admin/groups", json={"name": "Keys"})).status_code == 201
    role = {"name": "Keeper", "permissions": ["documents.read"]}
    assert (await admin.post("/api/v1/admin/roles", json=role)).status_code == 201
    documents = (await admin.get("/api/v1/documents")).json()["items"]
    run = {"type": "summarize", "input": {"document_ids": [documents[0]["id"]]}}
    assert (await admin.post("/api/v1/workflows", json=run)).status_code == 202
    found = {}
    async with tenant_session(res.sessions, company.tenant_id) as db:
        for name, query in IDS.items():
            where = " AND " if " WHERE " in query else " WHERE "
            row = await db.scalar(
                text(f"{query}{where}tenant_id = :t LIMIT 1"), {"t": company.tenant_id}
            )
            if row is not None:
                found[name] = str(row)
    return found


def routes(app: Any) -> list[tuple[str, str]]:
    spec = app.openapi()["paths"]
    return [(method.upper(), path) for path, item in spec.items() for method in item]


async def test_another_tenant_cannot_reach_any_object(
    victim: dict[str, str], app: Any, other: Company
) -> None:
    for expected in ("document_id", "conversation_id", "message_id", "workflow_id", "user_id"):
        assert expected in victim
    tried = 0
    async with Browser(app) as attacker:
        await attacker.sign_in(other, "admin")
        for method, path in routes(app):
            names = re.findall(r"{(\w+)}", path)
            if not names or not any(n in victim for n in names):
                continue
            url = path
            for name in names:
                url = url.replace(f"{{{name}}}", victim.get(name, "1"))
            send = getattr(attacker, method.lower())
            response = await (
                send(url, json={}) if method in ("POST", "PATCH", "PUT") else send(url)
            )
            tried += 1
            assert response.status_code in (403, 404, 405, 422, 501), (method, url, response.text)
            assert SECRET not in response.text, url
        for listing in ("/api/v1/documents", "/api/v1/chat/conversations", "/api/v1/workflows"):
            assert "Vault" not in (await attacker.get(listing)).text, listing
        found = await attacker.post("/api/v1/search", json={"query": "vault code"})
        assert SECRET not in found.text
    assert tried >= 20


async def test_signed_out_callers_get_nothing(victim: dict[str, str], app: Any) -> None:
    public = re.compile(r"/auth/(login|password|oidc|refresh)|/healthz|/readyz|/metrics")
    async with Browser(app) as stranger:
        for method, path in routes(app):
            if public.search(path):
                continue
            url = re.sub(r"{\w+}", str(uuid.uuid4()), path)
            send = getattr(stranger, method.lower())
            response = await (
                send(url, json={}) if method in ("POST", "PATCH", "PUT") else send(url)
            )
            assert response.status_code in (401, 403, 422), (method, url, response.status_code)


async def test_a_forged_session_is_refused(victim: dict[str, str], app: Any) -> None:
    for cookie in ("", "abc", "eyJhbGciOiJub25lIn0.eyJzdWIiOiIxIn0.", "' OR 1=1 --"):
        async with Browser(app) as forger:
            forger.cookies.set("eap_session", cookie)
            assert (await forger.get("/api/v1/users/me")).status_code == 401, cookie


@pytest.mark.parametrize(
    "payload", ["' OR '1'='1", "1; DROP TABLE users; --", "%' UNION SELECT password_hash --"]
)
async def test_sql_in_inputs_is_just_text(
    payload: str, victim: dict[str, str], admin: Browser
) -> None:
    for url in (
        "/api/v1/chat/conversations?q=",
        "/api/v1/documents?q=",
        "/api/v1/documents?cursor=",
    ):
        response = await admin.get(url + payload.replace("%", "%25"))
        assert response.status_code < 500 and "password_hash" not in response.text, url
    found = await admin.post("/api/v1/search", json={"query": payload})
    assert found.status_code == 200
    assert (await admin.get("/api/v1/users/me")).status_code == 200
