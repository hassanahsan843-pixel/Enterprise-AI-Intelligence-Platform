"""Workflows through the real API, with the relay and worker played in the test."""

# ruff: noqa: F811  (pytest fixtures are imported and then named as parameters)

import io
import uuid
from pathlib import Path
from typing import Any

import docx
import openpyxl
import pytest

from app.ai import workflows as core
from app.core.resources import Resources
from app.services import workflows
from app.workers import relay
from tests import files
from tests.integration.test_auth_api import Browser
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

OLD = "# Leave\n\n## Annual Leave\n\nEmployees receive 22 days of paid annual leave per year.\n"
NEW = "# Leave\n\n## Annual Leave\n\nEmployees receive 25 days of paid annual leave per year.\n"


async def run_pending(res: Resources, monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[tuple[Any, ...]] = []
    monkeypatch.setattr(relay, "dispatch", lambda *e: events.append(e))
    while await relay.relay_once(res):
        pass
    for tenant_id, kind, payload in events:
        if kind == "workflow.run":
            await workflows.execute(res, tenant_id, uuid.UUID(payload["run_id"]))


async def publish(
    browser: Browser, res: Resources, monkeypatch: pytest.MonkeyPatch, path: Path, **fields: Any
) -> str:
    response = await upload(browser, path, **fields)
    assert response.status_code == 202, response.text
    await drain(res, monkeypatch)
    return str(response.json()["id"])


@pytest.fixture
async def policies(
    tmp_path: Path, admin: Browser, res: Resources, monkeypatch: pytest.MonkeyPatch
) -> list[str]:
    ids = []
    for name, body in (("old", OLD), ("new", NEW)):
        path = files.text(tmp_path / f"{name}.md", body)
        ids.append(await publish(admin, res, monkeypatch, path, title=name, acl="tenant"))
    return ids


async def start(browser: Browser, kind: str, data: dict[str, Any]) -> Any:
    return await browser.post("/api/v1/workflows", json={"type": kind, "input": data})


async def finished(
    browser: Browser, res: Resources, monkeypatch: pytest.MonkeyPatch, response: Any
) -> dict[str, Any]:
    assert response.status_code == 202, response.text
    await run_pending(res, monkeypatch)
    result: dict[str, Any] = (
        await browser.get(f"/api/v1/workflows/{response.json()['id']}")
    ).json()
    return result


def test_comparison_reports_added_removed_and_changed() -> None:
    def passage(section: str, text: str) -> core.Passage:
        return core.Passage("d", "t", section, 1, text)

    found = core.compare(
        [passage("A", "One. Two."), passage("B", "Gone.")],
        [passage("A", "One. Three."), passage("C", "Fresh.")],
    )
    assert [(d["section"], d["change"], d["old"], d["new"]) for d in found] == [
        ("A", "changed", "Two.", "Three."),
        ("B", "removed", "Gone.", ""),
        ("C", "added", "", "Fresh."),
    ]


async def test_compare_and_export(
    policies: list[str], employee: Browser, res: Resources, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = await finished(
        employee, res, monkeypatch, await start(employee, "compare", {"document_ids": policies})
    )
    assert run["status"] == "succeeded", run
    [difference] = run["result"]["sections"][0]["differences"]
    assert "22 days" in difference["old"] and "25 days" in difference["new"]
    assert difference["new_source"]["document_id"] == policies[1]
    url = f"/api/v1/workflows/{run['id']}/export"
    word = await employee.get(url)
    text = "\n".join(
        cell.text
        for table in docx.Document(io.BytesIO(word.content)).tables
        for row in table.rows
        for cell in row.cells
    )
    assert "25 days" in text
    sheet = openpyxl.load_workbook(io.BytesIO((await employee.get(url + "?format=xlsx")).content))
    assert sheet.sheetnames == ["Section 1", "Sources"]
    assert "25 days" in (await employee.get(url + "?format=md")).text


async def test_contradictions_and_summary(
    policies: list[str], employee: Browser, res: Resources, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = {"document_ids": policies}
    run = await finished(
        employee, res, monkeypatch, await start(employee, "contradiction_check", data)
    )
    assert len(run["result"]["sections"][0]["contradictions"]) == 1
    run = await finished(employee, res, monkeypatch, await start(employee, "summarize", data))
    assert len(run["result"]["sections"][0]["documents"]) == 2


async def test_unreadable_documents_are_refused_and_hidden_later(
    tmp_path: Path,
    policies: list[str],
    admin: Browser,
    employee: Browser,
    res: Resources,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = files.text(tmp_path / "secret.md", NEW + "\nSecret.\n")
    secret = await publish(admin, res, monkeypatch, path, title="secret")
    refused = await start(employee, "compare", {"document_ids": [policies[0], secret]})
    assert refused.status_code == 404
    run = await finished(
        employee, res, monkeypatch, await start(employee, "summarize", {"document_ids": policies})
    )
    url = f"/api/v1/documents/{policies[0]}/acl"
    assert (await admin.put(url, json={"entries": []})).status_code == 204
    hidden = (await employee.get(f"/api/v1/workflows/{run['id']}")).json()
    assert hidden["result"] is None
    assert (await employee.get(f"/api/v1/workflows/{run['id']}/export")).status_code == 404
    assert (await admin.get(f"/api/v1/workflows/{run['id']}")).status_code == 404


async def test_external_report_needs_someone_elses_approval(
    policies: list[str],
    admin: Browser,
    employee: Browser,
    res: Resources,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    report = {
        "title": "For the auditor",
        "distribution": "external",
        "sections": [{"type": "compare", "input": {"document_ids": policies}}],
    }
    run = await finished(employee, res, monkeypatch, await start(employee, "report", report))
    assert run["status"] == "waiting_approval"
    export = f"/api/v1/workflows/{run['id']}/export"
    assert (await employee.get(export)).status_code == 409
    assert (await employee.get("/api/v1/approvals")).status_code == 403
    [waiting] = (await admin.get("/api/v1/approvals")).json()
    decision = f"/api/v1/approvals/{waiting['id']}/decision"
    assert (await admin.post(decision, json={"decision": "approve"})).status_code == 204
    assert (await admin.post(decision, json={"decision": "reject"})).status_code == 409
    assert (await employee.get(export)).status_code == 200


async def test_cancelled_runs_do_not_execute(
    policies: list[str], employee: Browser, res: Resources, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = await start(employee, "summarize", {"document_ids": policies})
    url = f"/api/v1/workflows/{started.json()['id']}"
    assert (await employee.post(url + "/cancel")).status_code == 202
    await run_pending(res, monkeypatch)
    run = (await employee.get(url)).json()
    assert run["status"] == "cancelled" and run["result"] is None
    assert (await employee.post(url + "/cancel")).status_code == 409


async def test_analytics_are_templates_with_department_limits(
    admin: Browser, employee: Browser, res: Resources, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = [
        {"dataset": "sales", "period": "2026-01-15", "value": "100.50"},
        {"dataset": "sales", "period": "2026-01-20", "value": "0.50"},
        {"dataset": "sales", "period": "2026-02-01", "value": "7"},
    ]
    added = await admin.post("/api/v1/admin/analytics/records", json={"records": records})
    assert added.status_code == 201, added.text
    run = await finished(
        admin, res, monkeypatch, await start(admin, "analytics", {"dataset": "sales"})
    )
    rows = run["result"]["sections"][0]["rows"]
    assert [(r["label"], r["total"]) for r in rows] == [("2026-01", 101.0), ("2026-02", 7.0)]
    assert (await start(employee, "analytics", {"dataset": "sales"})).status_code == 403
    for bad in (
        {"dataset": "users"},
        {"dataset": "sales; DROP TABLE users"},
        {"dataset": "sales", "group_by": "1) --"},
        {"dataset": "sales", "sql": "SELECT 1"},
    ):
        assert (await start(admin, "analytics", bad)).status_code == 422, bad


def test_spreadsheet_cells_cannot_start_formulas() -> None:
    result = {
        "title": "t",
        "generated_on": "2026-01-01",
        "sections": [
            {
                "type": "compare",
                "titles": ["a", "b"],
                "differences": [{"section": "=1+1", "change": "added", "old": "", "new": "@cmd"}],
            }
        ],
    }
    sheet = openpyxl.load_workbook(io.BytesIO(workflows.render(result, "xlsx")))["Section 1"]
    assert [c.value for c in sheet[3]] == ["'=1+1", "added", None, "'@cmd"]


async def test_content_health_lists_expired_documents(
    tmp_path: Path,
    admin: Browser,
    employee: Browser,
    res: Resources,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = files.text(tmp_path / "same.md", OLD)
    first = await publish(admin, res, monkeypatch, path, title="first", acl="tenant")
    patched = await admin.patch(f"/api/v1/documents/{first}", json={"expiry_date": "2020-01-01"})
    assert patched.status_code == 200, patched.text
    found = (await admin.get("/api/v1/admin/content-health")).json()
    assert [(d["title"], d["expired"]) for d in found["expiring"]] == [("first", True)]
    assert (await employee.get("/api/v1/admin/content-health")).status_code == 403
