"""Upload to published through the real API, database, object storage and virus scanner.

The message broker is replaced by running outbox events directly, and the embedding model
by a deterministic fake. Set EAP_BULK_DOCUMENTS to run the bulk ingestion check.
"""

import os
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.db import tenant_session
from app.core.resources import Resources
from app.ingestion import pipeline, services
from app.main import create_app
from app.models.documents import (
    Chunk,
    ChunkEmbeddingBgeM3,
    Document,
    DocumentJob,
    DocumentVersion,
)
from app.models.platform import OutboxEvent
from app.workers import relay
from tests import files
from tests.integration.conftest import Database, Roles
from tests.integration.test_auth_api import Browser, Company, _settings, admin_in, make_company


@pytest.fixture
async def company(roles: Roles) -> Company:
    return await make_company(roles)


@pytest.fixture
async def other(roles: Roles) -> Company:
    return await make_company(roles)


@pytest.fixture
async def app(database: Database, roles: Roles) -> AsyncIterator[Any]:
    settings = _settings(database, embedding_provider="fake")
    application = create_app(settings)
    application.state.resources = Resources(settings)
    await application.state.resources.redis.flushdb()
    async with application.state.resources.s3() as client:
        for bucket in settings.buckets:
            try:
                await client.create_bucket(Bucket=bucket)
            except client.exceptions.ClientError:
                pass
    # Events left by earlier tests would otherwise be processed here.
    async with roles.platform.begin() as conn:
        await conn.execute(delete(OutboxEvent))
    yield application
    await application.state.resources.close()


@pytest.fixture
async def res(app: Any) -> Resources:
    result: Resources = app.state.resources
    return result


@pytest.fixture
async def admin(app: Any, company: Company) -> AsyncIterator[Browser]:
    async with Browser(app) as browser:
        await admin_in(browser, company)
        yield browser


@pytest.fixture
async def employee(app: Any, company: Company) -> AsyncIterator[Browser]:
    async with Browser(app) as browser:
        await browser.sign_in(company, "employee")
        yield browser


async def drain(res: Resources, monkeypatch: pytest.MonkeyPatch) -> int:
    """Play the relay and the workers until nothing is left to do."""
    handled = 0
    while True:
        events: list[tuple[uuid.UUID, str, dict[str, Any]]] = []
        monkeypatch.setattr(relay, "dispatch", lambda *e, found=events: found.append(e))
        if not await relay.relay_once(res):
            return handled
        for tenant_id, kind, payload in events:
            handled += 1
            if kind == "ingest.stage":
                await pipeline.run_stage(
                    res, tenant_id, uuid.UUID(payload["version_id"]), payload["stage"]
                )
            else:
                await pipeline.purge_document(res, tenant_id, uuid.UUID(payload["document_id"]))


async def upload(browser: Browser, path: Path, **fields: Any) -> Any:
    data = {"title": fields.pop("title", path.name), **fields}
    return await browser.post(
        "/api/v1/documents", data=data, files={"file": (path.name, path.read_bytes())}
    )


async def state(browser: Browser, document_id: str) -> dict[str, Any]:
    response = await browser.get(f"/api/v1/documents/{document_id}/status")
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def chunks(res: Resources, company: Company, document_id: str, active: bool = True) -> list:
    async with tenant_session(res.sessions, company.tenant_id) as db:
        query = select(Chunk).where(Chunk.document_id == uuid.UUID(document_id))
        if active:
            query = query.where(Chunk.is_active)
        return list(await db.scalars(query.order_by(Chunk.ordinal)))


@pytest.mark.parametrize("name", list(files.SAMPLES))
async def test_every_format_is_published(
    name: str,
    tmp_path: Path,
    admin: Browser,
    res: Resources,
    company: Company,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    accepted = await upload(admin, files.sample(tmp_path, name), acl="tenant")
    assert accepted.status_code == 202, accepted.text
    document_id = accepted.json()["id"]
    await drain(res, monkeypatch)
    result = await state(admin, document_id)
    assert result["status"] == "published", result
    assert [s["stage"] for s in result["stages"]] == pipeline.ORDER
    stored = await chunks(res, company, document_id)
    assert stored and files.SAMPLES[name][1].lower() in " ".join(c.content for c in stored).lower()
    assert all("tenant:*" in c.acl_principals for c in stored)


async def test_running_stages_again_changes_nothing(
    tmp_path: Path,
    admin: Browser,
    res: Resources,
    company: Company,
    roles: Roles,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    accepted = (await upload(admin, files.sample(tmp_path, "docx"))).json()
    await drain(res, monkeypatch)
    version_id = uuid.UUID(accepted["version_id"])

    async def snapshot() -> list[Any]:
        async with tenant_session(res.sessions, company.tenant_id) as db:
            rows = await db.execute(
                select(
                    Chunk.id,
                    Chunk.content,
                    Chunk.is_active,
                    Chunk.acl_principals,
                    ChunkEmbeddingBgeM3.embedding,
                )
                .join(ChunkEmbeddingBgeM3, ChunkEmbeddingBgeM3.chunk_id == Chunk.id)
                .where(Chunk.document_version_id == version_id)
                .order_by(Chunk.ordinal)
            )
            return [(r[0], r[1], r[2], r[3], list(r[4])) for r in rows]

    before = await snapshot()
    for name in pipeline.ORDER:
        # A duplicate delivery of a finished stage does nothing.
        await pipeline.run_stage(res, company.tenant_id, version_id, name)
        # Forced to run again, as after a crash before the job was marked done.
        async with roles.platform.begin() as conn:
            await conn.execute(
                update(DocumentJob)
                .where(DocumentJob.document_version_id == version_id, DocumentJob.stage == name)
                .values(status="running")
            )
            await conn.execute(
                update(DocumentVersion)
                .where(DocumentVersion.id == version_id)
                .values(status=pipeline.STAGES[name].status)
            )
        await pipeline.run_stage(res, company.tenant_id, version_id, name)
    async with roles.platform.begin() as conn:
        await conn.execute(delete(OutboxEvent))
    # Re-indexing leaves rows inactive until publish ran again; the last stage restored it.
    assert await snapshot() == before


async def test_transient_errors_are_retried_without_duplicates(
    tmp_path: Path,
    admin: Browser,
    res: Resources,
    company: Company,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = services.embed_all
    calls = 0

    async def flaky(*args: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ConnectionError("model server restarting")
        return await real(*args)

    monkeypatch.setattr(services, "embed_all", flaky)
    accepted = (await upload(admin, files.sample(tmp_path, "txt"))).json()
    with pytest.raises(ConnectionError):
        await drain(res, monkeypatch)
    assert (await state(admin, accepted["id"]))["status"] == "embedding"
    # The broker delivers the same message again.
    version_id = uuid.UUID(accepted["version_id"])
    await pipeline.run_stage(res, company.tenant_id, version_id, "embed")
    await drain(res, monkeypatch)
    result = await state(admin, accepted["id"])
    assert result["status"] == "published"
    assert next(s for s in result["stages"] if s["stage"] == "embed")["attempt"] == 2
    assert len(await chunks(res, company, accepted["id"], active=False)) == 1


async def test_exhausted_retries_fail_visibly_and_can_be_retried(
    tmp_path: Path,
    admin: Browser,
    res: Resources,
    company: Company,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = services.embed_all

    async def down(*args: Any) -> Any:
        raise ConnectionError("down")

    monkeypatch.setattr(services, "embed_all", down)
    accepted = (await upload(admin, files.sample(tmp_path, "md"))).json()
    version_id = uuid.UUID(accepted["version_id"])
    with pytest.raises(ConnectionError):
        await drain(res, monkeypatch)
    for _ in range(pipeline.MAX_ATTEMPTS):
        try:
            await pipeline.run_stage(res, company.tenant_id, version_id, "embed")
        except ConnectionError:
            continue
    result = await state(admin, accepted["id"])
    assert (result["status"], result["error_code"]) == ("failed", "retries_exhausted")
    jobs = (await admin.get("/api/v1/admin/pipelines/jobs?status=dead")).json()["items"]
    assert [j["stage"] for j in jobs] == ["embed"]
    assert (await admin.get("/api/v1/admin/pipelines/stats")).json()["dead"] == 1

    monkeypatch.setattr(services, "embed_all", real)
    retry = await admin.post(f"/api/v1/admin/pipelines/jobs/{jobs[0]['id']}/retry")
    assert retry.status_code == 202, retry.text
    await drain(res, monkeypatch)
    assert (await state(admin, accepted["id"]))["status"] == "published"


@pytest.mark.parametrize(
    ("name", "build", "code"),
    [
        ("virus.txt", lambda p: files.text(p, files.EICAR), "malware_detected"),
        ("bomb.docx", files.zip_bomb, "zip_bomb"),
        ("locked.pdf", lambda p: files.pdf(p, password="x"), "encrypted_document"),  # noqa: S106
        ("fake.pdf", lambda p: files.text(p, "hello"), "type_mismatch"),
    ],
)
async def test_hostile_files_are_quarantined(
    name: str,
    build: Any,
    code: str,
    tmp_path: Path,
    admin: Browser,
    res: Resources,
    company: Company,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    accepted = (await upload(admin, build(tmp_path / name))).json()
    await drain(res, monkeypatch)
    result = await state(admin, accepted["id"])
    assert (result["status"], result["error_code"]) == ("rejected", code), result
    assert await chunks(res, company, accepted["id"], active=False) == []
    assert (await admin.get(f"/api/v1/documents/{accepted['id']}/download")).status_code == 409
    key = f"{company.tenant_id}/{accepted['id']}/{accepted['version_id']}/original"
    async with res.s3() as client:
        await client.head_object(Bucket=res.settings.bucket_quarantine, Key=key)
        with pytest.raises(client.exceptions.ClientError):
            await client.head_object(Bucket=res.settings.bucket_originals, Key=key)


async def test_duplicates_and_idempotency(
    tmp_path: Path, admin: Browser, res: Resources, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = files.sample(tmp_path, "txt")
    headers = {"Idempotency-Key": "abc"}
    body = {"data": {"title": "t"}, "files": {"file": ("a.txt", path.read_bytes())}}
    first = await admin.post("/api/v1/documents", headers=headers, **body)
    again = await admin.post("/api/v1/documents", headers=headers, **body)
    assert first.status_code == again.status_code == 202 and first.json() == again.json()
    duplicate = await admin.post("/api/v1/documents", **body)
    assert duplicate.status_code == 409 and "DOC-" in duplicate.json()["detail"]
    assert (await admin.get("/api/v1/documents")).json()["items"][0]["id"] == first.json()["id"]


async def test_new_version_keeps_old_one_searchable_until_published(
    tmp_path: Path,
    admin: Browser,
    res: Resources,
    company: Company,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = (await upload(admin, files.docx(tmp_path / "v1.docx", "The old rule."))).json()
    await drain(res, monkeypatch)
    new = files.docx(tmp_path / "v2.docx", "The new rule.")
    url = f"/api/v1/documents/{first['id']}/versions"
    second = await admin.post(url, files={"file": ("v2.docx", new.read_bytes())})
    assert second.status_code == 202, second.text
    assert (await state(admin, first["id"]))["status"] == "updating"
    assert "old rule" in " ".join(c.content for c in await chunks(res, company, first["id"]))
    await drain(res, monkeypatch)
    live = " ".join(c.content for c in await chunks(res, company, first["id"]))
    assert "new rule" in live and "old rule" not in live

    reprocessed = await admin.post(f"/api/v1/documents/{first['id']}/reprocess")
    assert reprocessed.status_code == 202
    assert await chunks(res, company, first["id"])  # still searchable meanwhile
    await drain(res, monkeypatch)
    versions = (await admin.get(url)).json()
    assert [v["version_no"] for v in versions] == [3, 2, 1]
    assert {c.document_version_id for c in await chunks(res, company, first["id"])} == {
        uuid.UUID(versions[0]["id"])
    }


async def test_access_changes_and_deletion_take_effect_at_once(
    tmp_path: Path,
    admin: Browser,
    employee: Browser,
    res: Resources,
    company: Company,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    accepted = (await upload(admin, files.sample(tmp_path, "pdf"), classification="1")).json()
    await drain(res, monkeypatch)
    url = f"/api/v1/documents/{accepted['id']}"
    me = str(company.users["employee"].id)
    for path in (url, f"{url}/status", f"{url}/download", f"{url}/preview", f"{url}/versions"):
        assert (await employee.get(path)).status_code == 404, path
    assert (await employee.get("/api/v1/documents")).json()["items"] == []

    entry = {"principal_type": "user", "principal_id": me}
    assert (await admin.put(f"{url}/acl", json={"entries": [entry]})).status_code == 204
    assert all(f"user:{me}" in c.acl_principals for c in await chunks(res, company, accepted["id"]))
    download = await employee.get(f"{url}/download")
    assert download.status_code == 200 and download.content.startswith(b"%PDF")
    assert download.headers["content-disposition"].startswith("attachment")
    assert "annual leave" in (await employee.get(f"{url}/preview?page=2")).json()["text"]
    assert (await employee.delete(url)).status_code == 403

    # Raising the classification above the reader's clearance removes access.
    assert (await admin.patch(url, json={"classification": 2})).status_code == 200
    assert {c.classification for c in await chunks(res, company, accepted["id"])} == {2}
    assert (await employee.get(url)).status_code == 404

    assert (await admin.delete(url)).status_code == 202
    # Before any worker has run, nothing is retrievable.
    assert await chunks(res, company, accepted["id"]) == []
    assert (await admin.get(url)).status_code == 404
    await drain(res, monkeypatch)
    assert await chunks(res, company, accepted["id"], active=False) == []
    async with tenant_session(res.sessions, company.tenant_id) as db:
        document = await db.get(Document, uuid.UUID(accepted["id"]))
        assert document is not None and document.status == "deleted"
    async with res.s3() as client:
        listed = await client.list_objects_v2(
            Bucket=res.settings.bucket_originals,
            Prefix=f"{company.tenant_id}/{accepted['id']}/",
        )
    assert listed.get("KeyCount", 0) == 0


async def test_upload_limits(
    tmp_path: Path, admin: Browser, employee: Browser, other: Company, company: Company
) -> None:
    path = files.sample(tmp_path, "txt")
    assert (await upload(employee, path)).status_code == 403
    assert (await upload(admin, path, classification="3")).status_code == 403
    for entry in (f"user:{other.users['employee'].id}", f"group:{other.group_id}", "user"):
        assert (await upload(admin, path, acl=entry)).status_code == 422, entry
    assert (await upload(admin, path, department_id=str(other.department_id))).status_code == 422
    program = files.text(tmp_path / "x.exe", "MZ")
    assert (await upload(admin, program)).status_code == 415
    assert (await admin.get("/api/v1/documents")).json()["items"] == []


async def test_other_tenants_cannot_touch_a_document(
    tmp_path: Path,
    app: Any,
    admin: Browser,
    other: Company,
    res: Resources,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    accepted = (await upload(admin, files.sample(tmp_path, "txt"), acl="tenant")).json()
    await drain(res, monkeypatch)
    url = f"/api/v1/documents/{accepted['id']}"
    async with Browser(app) as intruder:
        await admin_in(intruder, other, "platform")
        responses = [
            await intruder.get(url),
            await intruder.get(f"{url}/status"),
            await intruder.get(f"{url}/download"),
            await intruder.get(f"{url}/preview"),
            await intruder.patch(url, json={"title": "stolen"}),
            await intruder.put(f"{url}/acl", json={"entries": []}),
            await intruder.post(f"{url}/versions", files={"file": ("a.txt", b"x")}),
            await intruder.post(f"{url}/reprocess"),
            await intruder.delete(url),
        ]
        assert [r.status_code for r in responses] == [404] * len(responses)
        jobs = (await intruder.get("/api/v1/admin/pipelines/jobs")).json()["items"]
    assert jobs == []


@pytest.mark.skipif("EAP_BULK_DOCUMENTS" not in os.environ, reason="bulk run is opt-in")
async def test_bulk_ingestion(
    tmp_path: Path,
    admin: Browser,
    res: Resources,
    company: Company,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    total = int(os.environ["EAP_BULK_DOCUMENTS"])
    builders = [files.txt, files.markdown, files.csv, files.html, files.docx, files.eml]
    suffixes = ["txt", "md", "csv", "html", "docx", "eml"]
    for number in range(total):
        kind = number % len(builders)
        path = builders[kind](tmp_path / f"{number}.{suffixes[kind]}")
        if suffixes[kind] != "docx":
            path.write_bytes(path.read_bytes() + f"\n{number}\n".encode())
        else:
            files.docx(path, f"Document number {number}.")
        assert (await upload(admin, path)).status_code == 202
    await drain(res, monkeypatch)
    async with async_sessionmaker(res.engine)() as db:
        await db.execute(
            text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(company.tenant_id)}
        )
        rows = await db.execute(select(Document.status, func.count()).group_by(Document.status))
        counts = dict(rows.all())
    print(f"\nbulk result: {counts}")
    assert counts.get("published", 0) >= total * 0.99
    assert sum(counts.values()) == total
