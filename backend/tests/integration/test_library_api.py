"""Workspaces, saved prompts, bookmarks, sharing, exports, regeneration, prompt versions,
evaluation runs and connectors, through the real API."""

# ruff: noqa: F811  (pytest fixtures are imported and then named as parameters)

import asyncio
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.resources import Resources
from app.models.identity import User
from tests import files
from tests.integration.conftest import Roles
from tests.integration.test_auth_api import Browser, Company
from tests.integration.test_chat import (  # noqa: F401  (fixtures)
    admin,
    app,
    ask,
    company,
    conversation,
    drain,
    employee,
    fake,
    handbook,
    named,
    other,
    parse,
    res,
    upload,
)


async def answered(browser: Browser, handbook: str) -> tuple[str, str]:
    thread = await conversation(browser)
    events = await ask(browser, thread, "How many days of annual leave do employees receive?")
    return thread, named(events, "answer_start")["message_id"]


async def test_workspaces_narrow_their_conversations(
    tmp_path: Path,
    handbook: str,
    admin: Browser,
    employee: Browser,
    res: Resources,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other_doc = await upload(admin, files.text(tmp_path / "o.txt", "Leave rules for interns."))
    await drain(res, monkeypatch)
    body = {"name": "Interns", "document_filter": {"document_ids": [other_doc.json()["id"]]}}
    created = await employee.post("/api/v1/workspaces", json=body)
    assert created.status_code == 201, created.text
    space = created.json()["id"]
    bad = await employee.post(
        "/api/v1/workspaces", json={"name": "x", "document_filter": {"owner": "me"}}
    )
    assert bad.status_code == 422
    listed = (await employee.get("/api/v1/workspaces")).json()["items"]
    assert [w["id"] for w in listed] == [space]
    assert (await admin.get(f"/api/v1/workspaces/{space}")).status_code == 404  # not theirs

    thread = (
        await employee.post("/api/v1/chat/conversations", json={"workspace_id": space})
    ).json()["id"]
    events = await ask(employee, thread, "How many days of annual leave do employees receive?")
    # The handbook is outside the workspace, so it is never a source.
    cited = (
        [c["document_id"] for c in named(events, "citations")["citations"]]
        if any(e == "citations" for e, _ in events)
        else []
    )
    assert handbook not in cited
    in_space = await employee.get(f"/api/v1/chat/conversations?workspace_id={space}")
    assert [c["id"] for c in in_space.json()["items"]] == [thread]

    renamed = await employee.patch(
        f"/api/v1/workspaces/{space}", json={"name": "Renamed", "document_filter": {}}
    )
    assert renamed.json()["name"] == "Renamed"
    assert (await employee.delete(f"/api/v1/workspaces/{space}")).status_code == 204
    kept = await employee.get(f"/api/v1/chat/conversations/{thread}/messages")
    assert kept.status_code == 200  # conversations outlive their workspace


async def test_saved_prompts_are_private_unless_shared(
    employee: Browser, admin: Browser, company: Company, roles: Roles
) -> None:
    async with async_sessionmaker(roles.platform)() as db, db.begin():
        await db.execute(
            update(User)
            .where(User.id.in_([company.users["employee"].id, company.users["admin"].id]))
            .values(department_id=company.department_id)
        )
    mine = await employee.post(
        "/api/v1/saved-prompts", json={"title": "Leave", "body": "How much leave do I get?"}
    )
    team = await employee.post(
        "/api/v1/saved-prompts",
        json={"title": "Team", "body": "Summarise the policy.", "visibility": "department"},
    )
    assert mine.status_code == team.status_code == 201
    seen = {p["title"] for p in (await admin.get("/api/v1/saved-prompts")).json()["items"]}
    assert seen == {"Team"}
    url = f"/api/v1/saved-prompts/{team.json()['id']}"
    assert (await admin.get(url)).status_code == 200
    assert (await admin.patch(url, json={"title": "Mine", "body": "x"})).status_code == 403
    assert (await admin.get(f"/api/v1/saved-prompts/{mine.json()['id']}")).status_code == 404
    changed = await employee.patch(
        url, json={"title": "Team", "body": "New.", "visibility": "tenant"}
    )
    assert changed.json()["visibility"] == "tenant"
    assert (await employee.delete(url)).status_code == 204


async def test_bookmarks_sharing_and_exports(
    handbook: str, employee: Browser, admin: Browser, other: Company, company: Company
) -> None:
    thread, message = await answered(employee, handbook)
    for _ in range(2):  # bookmarking twice is harmless
        assert (
            await employee.post("/api/v1/bookmarks", json={"message_id": message})
        ).status_code == 201
    assert [b["message_id"] for b in (await employee.get("/api/v1/bookmarks")).json()["items"]] == [
        message
    ]
    assert (await admin.post("/api/v1/bookmarks", json={"message_id": message})).status_code == 404

    # Shared with the admin: readable, but not theirs to change.
    assert (await admin.get(f"/api/v1/chat/conversations/{thread}/messages")).status_code == 404
    target = {"principal": f"user:{company.users['admin'].id}"}
    assert (
        await employee.post(f"/api/v1/chat/conversations/{thread}/share", json=target)
    ).status_code == 204
    stranger = {"principal": f"user:{other.users['employee'].id}"}
    refused = await employee.post(f"/api/v1/chat/conversations/{thread}/share", json=stranger)
    assert refused.status_code == 422
    assert (await employee.get(f"/api/v1/chat/conversations/{thread}/shares")).json() == [
        target["principal"]
    ]
    read = await admin.get(f"/api/v1/chat/conversations/{thread}/messages")
    assert read.status_code == 200 and len(read.json()["items"]) == 2
    shared = (await admin.get("/api/v1/chat/conversations?shared=true")).json()["items"]
    assert [c["id"] for c in shared] == [thread]
    assert (
        await admin.patch(f"/api/v1/chat/conversations/{thread}", json={"title": "x"})
    ).status_code == 404

    for kind, magic in (
        ("pdf", b"%PDF"),
        ("docx", b"PK"),
        ("xlsx", b"PK"),
        ("md", b"# "),
        ("csv", b"role"),
    ):
        made = await admin.post(
            "/api/v1/exports",
            json={"source_type": "conversation", "source_id": thread, "format": kind},
        )
        assert made.status_code == 202, made.text
        assert made.json()["status"] == "ready"
        got = await admin.get(made.json()["download_url"])
        assert got.status_code == 200 and got.content.startswith(magic), kind
        if kind == "md":
            assert b"25 days" in got.content and b"[S1] Leave" in got.content
        # Exports are personal.
        assert (await employee.get(f"/api/v1/exports/{made.json()['id']}")).status_code == 404

    principal = target["principal"]
    unshared = await employee.delete(f"/api/v1/chat/conversations/{thread}/shares/{principal}")
    assert unshared.status_code == 204
    assert (await admin.get(f"/api/v1/chat/conversations/{thread}/messages")).status_code == 404

    # Shared again by email; a bookmark the admin makes goes when access goes.
    by_email = {"principal": f"email:{company.users['admin'].email.upper()}"}
    assert (
        await employee.post(f"/api/v1/chat/conversations/{thread}/share", json=by_email)
    ).status_code == 204
    assert (await employee.get(f"/api/v1/chat/conversations/{thread}/shares")).json() == [principal]
    stranger_mail = {"principal": f"email:{other.users['employee'].email}"}
    assert (
        await employee.post(f"/api/v1/chat/conversations/{thread}/share", json=stranger_mail)
    ).status_code == 422
    assert (await admin.post("/api/v1/bookmarks", json={"message_id": message})).status_code == 201
    marked = (await admin.get("/api/v1/bookmarks")).json()["items"]
    assert marked[0]["conversation_id"] == thread and "25 days" in marked[0]["excerpt"]
    await employee.delete(f"/api/v1/chat/conversations/{thread}/shares/{principal}")
    assert (await admin.get("/api/v1/bookmarks")).json()["items"] == []
    report = await admin.post(
        "/api/v1/exports", json={"source_type": "report", "source_id": thread, "format": "md"}
    )
    assert report.status_code == 422


async def test_regenerate_answers_again_without_a_new_question(
    handbook: str, employee: Browser, res: Resources
) -> None:
    thread, message = await answered(employee, handbook)
    again = await employee.post(f"/api/v1/chat/messages/{message}/regenerate")
    assert again.status_code == 202, again.text
    new_id = again.json()["id"]
    assert new_id != message
    events = parse((await employee.get(f"/api/v1/chat/messages/{new_id}/events")).text)
    assert named(events, "answer_complete")["status"] == "answered"
    roles = [
        m["role"]
        for m in (await employee.get(f"/api/v1/chat/conversations/{thread}/messages")).json()[
            "items"
        ]
    ]
    assert roles == ["user", "assistant", "assistant"]
    question = (await employee.get(f"/api/v1/chat/conversations/{thread}/messages")).json()[
        "items"
    ][0]
    refused = await employee.post(f"/api/v1/chat/messages/{question['id']}/regenerate")
    assert refused.status_code == 422


async def test_prompt_versions_go_live_only_after_a_passing_evaluation(
    handbook: str, admin: Browser, res: Resources
) -> None:
    created = await admin.post(
        "/api/v1/admin/prompts", json={"key": "rag.answer", "body": "Answer from ${tenant_name}."}
    )
    assert created.status_code == 201, created.text
    prompt = created.json()["id"]
    assert created.json()["active_version"] is None
    duplicate = await admin.post("/api/v1/admin/prompts", json={"key": "rag.answer", "body": "x"})
    assert duplicate.status_code == 409
    updated = await admin.patch(
        f"/api/v1/admin/prompts/{prompt}", json={"key": "rag.answer", "body": "Version two."}
    )
    assert updated.status_code == 200
    versions = (await admin.get(f"/api/v1/admin/prompts/{prompt}/versions")).json()
    assert [v["version"] for v in versions] == [2, 1] and {v["status"] for v in versions} == {
        "draft"
    }

    cases: list[dict[str, Any]] = [
        {
            "category": "factual",
            "question": "How many days of annual leave?",
            "expected_doc_ids": [handbook],
        },
        {"category": "none", "question": "Who won the 1930 world cup?", "must_abstain": True},
    ]
    dataset = await admin.post(
        "/api/v1/admin/evaluations/datasets", json={"name": "smoke", "version": 1, "cases": cases}
    )
    assert dataset.status_code == 201, dataset.text
    assert dataset.json()["category_counts"] == {"factual": 1, "none": 1}
    wrong = cases[:1] + [
        {"category": "x", "question": "q", "expected_doc_ids": [str(uuid.uuid4())]}
    ]
    assert (
        await admin.post(
            "/api/v1/admin/evaluations/datasets", json={"name": "bad", "version": 1, "cases": wrong}
        )
    ).status_code == 422

    async def run(config: dict[str, Any]) -> dict[str, Any]:
        started = await admin.post(
            "/api/v1/admin/evaluations/run",
            json={"dataset_id": dataset.json()["id"], "suite": "retrieval", "config": config},
        )
        assert started.status_code == 202, started.text
        url = f"/api/v1/admin/evaluations/runs/{started.json()['id']}"
        for _ in range(100):
            found: dict[str, Any] = (await admin.get(url)).json()
            if found["status"] in ("succeeded", "failed"):
                return found
            await asyncio.sleep(0.1)
        raise AssertionError("the evaluation did not finish")

    first = await run({})
    assert first["status"] == "succeeded" and first["summary"]["cases"] == 2
    assert first["summary"]["recall5"] == 1.0 and first["summary"]["unauthorized_docs"] == 0
    second = await run({"note": "again"})
    compared = await admin.get(
        f"/api/v1/admin/evaluations/compare?a={first['id']}&b={second['id']}"
    )
    assert compared.json()["deltas"]["recall5"] == 0.0
    listed = (await admin.get("/api/v1/admin/evaluations/runs")).json()["items"]
    assert [r["id"] for r in listed] == [second["id"], first["id"]]
    refused = await admin.post(
        "/api/v1/admin/evaluations/run",
        json={"dataset_id": dataset.json()["id"], "suite": "generation"},
    )
    assert refused.status_code == 422

    activate = f"/api/v1/admin/prompts/{prompt}/versions/2/activate"
    if first["gate_passed"]:
        assert (await admin.post(activate, json={"eval_run_id": first["id"]})).status_code == 204
        assert (await admin.get(f"/api/v1/admin/prompts/{prompt}")).json()["active_version"] == 2
    else:
        assert (await admin.post(activate, json={"eval_run_id": first["id"]})).status_code == 409
    assert (await admin.delete(f"/api/v1/admin/prompts/{prompt}")).status_code == 204
    assert (await admin.get(f"/api/v1/admin/prompts/{prompt}")).json()["active_version"] is None


async def test_folder_connector_syncs_incrementally(
    tmp_path: Path,
    admin: Browser,
    res: Resources,
    company: Company,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "shares"
    source = root / str(company.tenant_id) / "hr"  # each organization has its own folder
    source.mkdir(parents=True)
    (source / "leave.txt").write_text("Leave is 25 days.", encoding="utf-8")
    (source / "notes.exe").write_bytes(b"MZ")  # not a supported format: skipped
    (root / "secret.txt").write_text("Outside the connector's folder.", encoding="utf-8")
    neighbour = root / str(uuid.uuid4()) / "hr"  # another organization's folder
    neighbour.mkdir(parents=True)
    body: dict[str, Any] = {"name": "HR share", "kind": "folder", "config": {"path": "hr"}}

    off = await admin.post("/api/v1/admin/connectors", json=body)
    assert off.status_code == 422  # no connector root configured
    monkeypatch.setattr(res.settings, "connector_root", str(root))
    escape = await admin.post("/api/v1/admin/connectors", json=body | {"config": {"path": "../.."}})
    assert escape.status_code == 422
    for path in ("..", f"../{neighbour.parent.name}/hr", str(neighbour)):
        refused = await admin.post(
            "/api/v1/admin/connectors", json=body | {"config": {"path": path}}
        )
        assert refused.status_code == 422, path
    s3 = await admin.post(
        "/api/v1/admin/connectors",
        json={"name": "b", "kind": "s3", "config": {"bucket": res.settings.bucket_originals}},
    )
    assert s3.status_code == 422  # the platform's own buckets are never open to connectors
    created = await admin.post("/api/v1/admin/connectors", json=body)
    assert created.status_code == 201, created.text
    url = f"/api/v1/admin/connectors/{created.json()['id']}"

    first = await admin.post(f"{url}/sync")
    assert first.json() == {"added": 1, "updated": 0, "unchanged": 0, "deleted": 0, "failed": 0}
    await drain(res, monkeypatch)
    again = await admin.post(f"{url}/sync")
    assert again.json()["unchanged"] == 1 and again.json()["added"] == 0
    (source / "leave.txt").write_text("Leave is 28 days.", encoding="utf-8")
    changed = await admin.post(f"{url}/sync")
    assert changed.json()["updated"] == 1
    await drain(res, monkeypatch)
    documents = (await admin.get("/api/v1/documents")).json()["items"]
    assert [d["title"] for d in documents] == ["leave"]
    versions = (await admin.get(f"/api/v1/documents/{documents[0]['id']}/versions")).json()
    assert len(versions) == 2

    (source / "leave.txt").unlink()
    kept = await admin.post(f"{url}/sync")
    assert kept.json()["deleted"] == 0  # delete_missing is off
    await admin.patch(url, json=body | {"config": {"path": "hr", "delete_missing": True}})
    # Changing the source resets the cursor: nothing is known, so nothing is deleted.
    assert (await admin.post(f"{url}/sync")).json()["deleted"] == 0
    runs = (await admin.get(f"{url}/runs")).json()
    assert len(runs) == 5 and {r["status"] for r in runs} == {"succeeded"}

    cloud = await admin.post(
        "/api/v1/admin/connectors", json={"name": "sp", "kind": "sharepoint", "config": {}}
    )
    assert (
        await admin.post(f"/api/v1/admin/connectors/{cloud.json()['id']}/sync")
    ).status_code == 422
    assert (await admin.delete(url)).status_code == 204


async def test_s3_connector_reads_only_this_organizations_prefix(
    admin: Browser, res: Resources, company: Company, monkeypatch: pytest.MonkeyPatch
) -> None:
    bucket = "connector-test"
    async with res.s3() as s3:
        try:
            await s3.create_bucket(Bucket=bucket)
        except s3.exceptions.ClientError:
            pass  # left by an earlier run
        mine = f"{company.tenant_id}/hr/leave.txt"
        theirs = f"{uuid.uuid4()}/hr/salaries.txt"
        await s3.put_object(Bucket=bucket, Key=mine, Body=b"Leave is 25 days.")
        await s3.put_object(Bucket=bucket, Key=theirs, Body=b"Another organization's file.")
        await s3.put_object(Bucket=bucket, Key=f"{company.tenant_id}/hr/x.exe", Body=b"MZ")
    body: dict[str, Any] = {"name": "HR bucket", "kind": "s3", "config": {"bucket": bucket}}
    assert (await admin.post("/api/v1/admin/connectors", json=body)).status_code == 422
    monkeypatch.setattr(res.settings, "connector_buckets", [bucket])
    created = await admin.post("/api/v1/admin/connectors", json=body)
    assert created.status_code == 201, created.text
    url = f"/api/v1/admin/connectors/{created.json()['id']}"
    # Even with an empty prefix, the listing starts inside this organization's folder.
    first = await admin.post(f"{url}/sync")
    assert first.json() == {"added": 1, "updated": 0, "unchanged": 0, "deleted": 0, "failed": 0}
    other = theirs.split("/")[0]
    for prefix in (f"../{other}/", f"hr/../../{other}/", "..", f"..\\{other}"):
        escape = body | {"config": {"bucket": bucket, "prefix": prefix}}
        assert (await admin.patch(url, json=escape)).status_code == 422, prefix
    assert (await admin.post(f"{url}/sync")).json()["unchanged"] == 1
    await drain(res, monkeypatch)
    titles = [d["title"] for d in (await admin.get("/api/v1/documents")).json()["items"]]
    assert titles == ["leave"]


async def test_busy_processes_and_spent_budgets_refuse_new_answers(
    handbook: str, employee: Browser, res: Resources, company: Company, roles: Roles
) -> None:
    from app.core import reliability
    from app.models.identity import TenantQuota
    from app.models.platform import UsageRecord

    reliability.reset()
    thread = await conversation(employee)
    body = {"conversation_id": thread, "content": "How much leave?", "client_message_id": "a"}
    hold = reliability.lane("answers").take(0)
    res.settings.max_concurrent_answers, saved = 1, res.settings.max_concurrent_answers
    try:
        busy = await employee.post("/api/v1/chat/stream", json=body)
        assert busy.status_code == 503 and busy.headers["Retry-After"] == "5"
    finally:
        hold()
        res.settings.max_concurrent_answers = saved
    assert reliability.lane("answers").active == 0
    assert (await employee.post("/api/v1/chat/stream", json=body)).status_code == 200
    await asyncio.gather(*res.tasks)
    assert reliability.lane("answers").active == 0  # released when the answer finished

    async with async_sessionmaker(roles.platform)() as db, db.begin():
        db.add(TenantQuota(tenant_id=company.tenant_id, monthly_cost_limit_usd=1))
        db.add(UsageRecord(tenant_id=company.tenant_id, purpose="chat", cost_usd=1.5))
    spent = await employee.post("/api/v1/chat/stream", json=body | {"client_message_id": "b"})
    assert spent.status_code == 429 and "spending" in spent.text


async def test_search_inside_a_workspace(
    tmp_path: Path,
    handbook: str,
    admin: Browser,
    employee: Browser,
    res: Resources,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    memo = await upload(
        admin, files.text(tmp_path / "m.txt", "Annual leave memo for interns."), acl="tenant"
    )
    await drain(res, monkeypatch)
    space = (
        await employee.post(
            "/api/v1/workspaces",
            json={"name": "Memo", "document_filter": {"document_ids": [memo.json()["id"]]}},
        )
    ).json()["id"]
    found = await employee.post(
        "/api/v1/search", json={"query": "annual leave", "filters": {"workspace_id": space}}
    )
    assert found.status_code == 200, found.text
    assert {h["document_id"] for h in found.json()["items"]} == {memo.json()["id"]}
    disjoint = await employee.post(
        "/api/v1/search",
        json={
            "query": "annual leave",
            "filters": {"workspace_id": space, "document_ids": [handbook]},
        },
    )
    assert disjoint.json()["items"] == []
    other = await admin.post(
        "/api/v1/search", json={"query": "leave", "filters": {"workspace_id": space}}
    )
    assert other.status_code == 404  # someone else's workspace


async def test_search_falls_back_to_keywords_when_embeddings_fail(
    handbook: str, employee: Browser, res: Resources, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.ai.retrieval import engine

    async def down(*_: Any) -> list[float]:
        raise httpx.ConnectError("model server down")

    monkeypatch.setattr(engine, "_embed", down)
    found = await employee.post("/api/v1/search", json={"query": "annual leave days"})
    assert found.status_code == 200, found.text
    assert found.json()["degraded"] == ["vector"]
    assert [h["document_id"] for h in found.json()["items"]] == [handbook]
