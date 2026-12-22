"""Documents, ingestion visibility, connectors and search."""

import json
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from app.ai import query as queries
from app.ai.retrieval import engine, search
from app.ai.retrieval.types import Candidate, Config, Filters
from app.api.deps import current, resources, transaction
from app.api.v1.common import Cursor, Limit
from app.core import reliability
from app.domain.lifecycle import DocumentStatus
from app.ingestion import formats, services
from app.ingestion.pipeline import ORDER, stage_event, sync_document_status
from app.models.documents import (
    Chunk,
    ConnectorConfig,
    ConnectorSyncRun,
    Document,
    DocumentJob,
    DocumentVersion,
)
from app.models.identity import Department
from app.models.platform import OutboxEvent
from app.schemas.common import Page
from app.schemas.documents import (
    AclUpdate,
    ConnectorOut,
    ConnectorWrite,
    DocumentOut,
    DocumentUpdate,
    JobOut,
    PipelineStats,
    PreviewOut,
    SearchHit,
    SearchRequest,
    SearchResponse,
    StageOut,
    StatusOut,
    VersionOut,
)
from app.services import audit, connectors, documents, library, permissions

router = APIRouter()


def _after(cursor: str) -> UUID:
    try:
        return UUID(cursor)
    except ValueError as exc:
        raise HTTPException(422, "Invalid cursor") from exc


@router.get("/documents")
async def list_documents(
    request: Request, cursor: Cursor = None, limit: Limit = 50
) -> Page[DocumentOut]:
    """Newest first, only what the caller may read."""
    async with transaction(request) as db:
        rules = await permissions.load_rules(db)
        query = select(Document).where(*permissions.document_filter(current(request), rules))
        if cursor:
            query = query.where(Document.id < _after(cursor))
        rows = (await db.scalars(query.order_by(Document.id.desc()).limit(limit + 1))).all()
        items = [DocumentOut.model_validate(r) for r in rows[:limit]]
    return Page(items=items, next_cursor=str(items[-1].id) if len(rows) > limit else None)


@router.get("/documents/{document_id}")
async def get_document(document_id: UUID, request: Request) -> DocumentOut:
    async with transaction(request) as db:
        found = await documents.readable(db, current(request), document_id)
        return DocumentOut.model_validate(found)


@router.patch("/documents/{document_id}")
async def update_document(document_id: UUID, body: DocumentUpdate, request: Request) -> DocumentOut:
    ctx = current(request)
    # Only these may be cleared; the rest ignore null.
    clearable = {"department_id", "document_type", "effective_date", "expiry_date"}
    changes = {
        k: v
        for k, v in body.model_dump(exclude_unset=True).items()
        if v is not None or k in clearable
    }
    async with transaction(request) as db:
        document = await documents.readable(db, ctx, document_id, lock=True)
        if "classification" in changes:
            documents.check_classification(ctx, changes["classification"])
        await documents.check_references(db, changes.get("department_id"), [])
        for name, value in changes.items():
            setattr(document, name, value)
        await db.execute(
            update(Chunk)
            .where(Chunk.document_id == document.id)
            .values(classification=document.classification, department_id=document.department_id)
        )
        meta = body.model_dump(mode="json", exclude_unset=True, exclude={"title"})
        documents.record(db, ctx, audit.client_of(request), "document.update", document.id, meta)
        await db.flush()
        await db.refresh(document)
        return DocumentOut.model_validate(document)


@router.put("/documents/{document_id}/acl", status_code=204, response_model=None)
async def replace_acl(document_id: UUID, body: AclUpdate, request: Request) -> None:
    ctx = current(request)
    async with transaction(request) as db:
        document = await documents.readable(db, ctx, document_id, lock=True)
        await documents.replace_acl(db, ctx, document, body.entries)
        meta = {"entries": [e.model_dump(mode="json") for e in body.entries]}
        documents.record(
            db, ctx, audit.client_of(request), "document.acl.change", document.id, meta
        )


@router.get("/documents/{document_id}/status")
async def get_document_status(document_id: UUID, request: Request) -> StatusOut:
    async with transaction(request) as db:
        document = await documents.readable(db, current(request), document_id)
        version = await documents.latest_version(db, document.id)
        jobs = (
            await db.scalars(
                select(DocumentJob).where(DocumentJob.document_version_id == version.id)
            )
        ).all()
        return StatusOut(
            status=DocumentStatus(document.status),
            version_status=DocumentStatus(version.status),
            error_code=(version.error or {}).get("code"),
            stages=[
                StageOut.model_validate(j) for j in sorted(jobs, key=lambda j: ORDER.index(j.stage))
            ],
        )


@router.get("/documents/{document_id}/versions")
async def list_versions(document_id: UUID, request: Request) -> list[VersionOut]:
    async with transaction(request) as db:
        await documents.readable(db, current(request), document_id)
        rows = await db.scalars(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == document_id)
            .order_by(DocumentVersion.version_no.desc())
        )
        return [VersionOut.model_validate(r) for r in rows]


async def _published(request: Request, document_id: UUID, action: str) -> tuple[str, str, str]:
    """(title, mime type, storage prefix or key) of the published version, audited.
    Files that have not passed scanning and processing are never served."""
    ctx = current(request)
    async with transaction(request) as db:
        document = await documents.readable(db, ctx, document_id)
        if document.current_version_id is None:
            raise HTTPException(409, "The document has not finished processing")
        version = await db.get(DocumentVersion, document.current_version_id)
        assert version is not None  # noqa: S101
        documents.record(db, ctx, audit.client_of(request), action, document.id)
        if action == "document.preview":
            return document.title, version.mime_type, f"{ctx.tenant_id}/{document.id}/{version.id}"
        return document.title, version.mime_type, version.storage_key


@router.get("/documents/{document_id}/preview")
async def preview_document(document_id: UUID, request: Request, page: int = 1) -> PreviewOut:
    """The extracted text of one page."""
    _, _, prefix = await _published(request, document_id, "document.preview")
    res = resources(request)
    raw = await services.get_bytes(res, res.settings.bucket_derived, f"{prefix}/clean.json")
    blocks = json.loads(raw)["blocks"]
    pages = max((b["page"] for b in blocks), default=1)
    if not 1 <= page <= pages:
        raise HTTPException(404, "No such page")
    text = "\n\n".join(b["text"] for b in blocks if b["page"] == page)
    return PreviewOut(page=page, page_count=pages, text=text)


@router.get("/documents/{document_id}/download", response_class=StreamingResponse)
async def download_document(document_id: UUID, request: Request) -> StreamingResponse:
    title, mime, key = await _published(request, document_id, "document.download")
    res = resources(request)

    async def body() -> AsyncIterator[bytes]:
        async with res.s3() as client:
            response = await client.get_object(Bucket=res.settings.bucket_originals, Key=key)
            stream = response["Body"]
            async with stream:
                while chunk := await stream.read(64 * 1024):
                    yield chunk

    extension = next(k for k, v in formats.MIME_TYPES.items() if v == mime)
    name = quote(f"{title}.{extension}", safe="")
    # Always an attachment: an uploaded HTML file must not render on this origin.
    return StreamingResponse(
        body(),
        media_type=mime,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}"},
    )


@router.delete("/documents/{document_id}", status_code=202, response_model=None)
async def delete_document(document_id: UUID, request: Request) -> None:
    ctx = current(request)
    async with transaction(request) as db:
        document = await documents.readable(db, ctx, document_id, lock=True)
        await documents.delete_document(db, ctx, document)
        documents.record(db, ctx, audit.client_of(request), "document.delete", document.id)


@router.post("/documents/{document_id}/reprocess", status_code=202, response_model=None)
async def reprocess_document(document_id: UUID, request: Request) -> None:
    ctx = current(request)
    async with transaction(request) as db:
        document = await documents.readable(db, ctx, document_id, lock=True)
        await documents.reprocess(db, ctx, document)
        documents.record(db, ctx, audit.client_of(request), "document.reprocess", document.id)


def _audit_connector(db: Any, request: Request, action: str, connector_id: UUID) -> None:
    ctx = current(request)
    audit.record(
        db,
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        client=audit.client_of(request),
        action=action,
        resource_type="connector",
        resource_id=connector_id,
    )


async def _connector(db: Any, connector_id: UUID) -> ConnectorConfig:
    found: ConnectorConfig | None = await db.scalar(
        select(ConnectorConfig).where(ConnectorConfig.id == connector_id)
    )
    if found is None:
        raise HTTPException(404, "Connector not found")
    return found


@router.get("/admin/connectors")
async def list_connectors(
    request: Request, cursor: Cursor = None, limit: Limit = 50
) -> Page[ConnectorOut]:
    query = select(ConnectorConfig)
    if cursor:
        query = query.where(ConnectorConfig.id > _after(cursor))
    async with transaction(request) as db:
        rows = (await db.scalars(query.order_by(ConnectorConfig.id).limit(limit + 1))).all()
        items = [ConnectorOut.model_validate(r) for r in rows[:limit]]
    return Page(items=items, next_cursor=str(items[-1].id) if len(rows) > limit else None)


@router.post("/admin/connectors", status_code=201)
async def create_connector(body: ConnectorWrite, request: Request) -> ConnectorOut:
    ctx, res = current(request), resources(request)
    config = connectors.check_config(res.settings, ctx.tenant_id, body.kind, body.config)
    try:
        async with transaction(request) as db:
            found = ConnectorConfig(
                tenant_id=ctx.tenant_id,
                name=body.name,
                kind=body.kind,
                config=config,
                credential_ref=body.credential_ref,
                enabled=body.enabled,
            )
            db.add(found)
            await db.flush()
            _audit_connector(db, request, "connector.create", found.id)
            await db.refresh(found)
            return ConnectorOut.model_validate(found)
    except IntegrityError as exc:
        raise HTTPException(409, "A connector with that name exists") from exc


@router.get("/admin/connectors/{connector_id}")
async def get_connector(connector_id: UUID, request: Request) -> ConnectorOut:
    async with transaction(request) as db:
        return ConnectorOut.model_validate(await _connector(db, connector_id))


@router.patch("/admin/connectors/{connector_id}")
async def update_connector(
    connector_id: UUID, body: ConnectorWrite, request: Request
) -> ConnectorOut:
    ctx, res = current(request), resources(request)
    config = connectors.check_config(res.settings, ctx.tenant_id, body.kind, body.config)
    async with transaction(request) as db:
        found = await _connector(db, connector_id)
        if body.kind != found.kind:
            raise HTTPException(422, "A connector's kind cannot change")
        if config != found.config:
            found.cursor = None  # another source: the next sync starts over
        found.name, found.config, found.enabled = body.name, config, body.enabled
        found.credential_ref = body.credential_ref
        _audit_connector(db, request, "connector.update", found.id)
        await db.flush()
        await db.refresh(found)
        return ConnectorOut.model_validate(found)


@router.delete("/admin/connectors/{connector_id}", status_code=204, response_model=None)
async def delete_connector(connector_id: UUID, request: Request) -> None:
    """Documents it brought in stay; delete them like any other document."""
    async with transaction(request) as db:
        found = await _connector(db, connector_id)
        await db.execute(delete(ConnectorSyncRun).where(ConnectorSyncRun.connector_id == found.id))
        await db.delete(found)
        _audit_connector(db, request, "connector.delete", connector_id)


@router.post("/admin/connectors/{connector_id}/sync", status_code=202)
async def sync_connector(connector_id: UUID, request: Request) -> dict[str, int]:
    """Runs the listing and upload now; parsing and indexing continue in the workers."""
    return await connectors.sync(
        resources(request), current(request), audit.client_of(request), connector_id
    )


@router.get("/admin/connectors/{connector_id}/runs")
async def list_connector_runs(connector_id: UUID, request: Request) -> list[dict[str, Any]]:
    async with transaction(request) as db:
        await _connector(db, connector_id)
        rows = await db.scalars(
            select(ConnectorSyncRun)
            .where(ConnectorSyncRun.connector_id == connector_id)
            .order_by(ConnectorSyncRun.id.desc())
            .limit(20)
        )
        return [
            {
                "id": str(r.id),
                "status": r.status,
                "stats": r.stats,
                "created_at": r.created_at.isoformat(),
                "finished_at": r.finished_at.isoformat() if r.finished_at else None,
            }
            for r in rows
        ]


@router.get("/admin/pipelines/jobs")
async def list_jobs(
    request: Request,
    status: str | None = None,
    stage: str | None = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> Page[JobOut]:
    query = select(DocumentJob)
    if status:
        query = query.where(DocumentJob.status == status)
    if stage:
        query = query.where(DocumentJob.stage == stage)
    if cursor:
        query = query.where(DocumentJob.id < _after(cursor))
    async with transaction(request) as db:
        rows = (await db.scalars(query.order_by(DocumentJob.id.desc()).limit(limit + 1))).all()
        items = [JobOut.model_validate(r) for r in rows[:limit]]
    return Page(items=items, next_cursor=str(items[-1].id) if len(rows) > limit else None)


@router.post("/admin/pipelines/jobs/{job_id}/retry", status_code=202, response_model=None)
async def retry_job(job_id: UUID, request: Request) -> None:
    """Start the failed version over. Stages are idempotent and embeddings are cached."""
    ctx = current(request)
    async with transaction(request) as db:
        job = await db.scalar(select(DocumentJob).where(DocumentJob.id == job_id))
        if job is None:
            raise HTTPException(404, "Job not found")
        version = await db.get(DocumentVersion, job.document_version_id)
        assert version is not None  # noqa: S101
        document = await db.get(Document, version.document_id, with_for_update=True)
        assert document is not None  # noqa: S101
        if version.status != DocumentStatus.FAILED or document.deleted_at is not None:
            raise HTTPException(409, "Only failed versions can be retried")
        await db.execute(delete(DocumentJob).where(DocumentJob.document_version_id == version.id))
        version.status, version.error = DocumentStatus.UPLOADED, None
        sync_document_status(document, version)
        db.add(stage_event(ctx.tenant_id, version.id, "validate"))
        documents.record(db, ctx, audit.client_of(request), "document.retry", document.id)


@router.get("/admin/pipelines/stats")
async def pipeline_stats(request: Request) -> PipelineStats:
    async with transaction(request) as db:
        rows = await db.execute(
            select(DocumentJob.status, func.count()).group_by(DocumentJob.status)
        )
        counts = {status: count for status, count in rows}
        queued = await db.scalar(
            select(func.count()).select_from(OutboxEvent).where(OutboxEvent.published_at.is_(None))
        )
    return PipelineStats(
        queued=queued or 0,
        running=counts.get("running", 0),
        failed=counts.get("failed", 0),
        dead=counts.get("dead", 0),
    )


@router.post("/search")
async def search_documents(
    body: SearchRequest, request: Request, response: Response
) -> SearchResponse:
    """Documents ranked by their best passage. Facets describe the matches only, so they
    never reveal anything the caller cannot open."""
    if body.cursor and not body.cursor.isdigit():
        raise HTTPException(422, "Invalid cursor")
    ctx, res = current(request), resources(request)
    chosen = body.filters
    filters = Filters(
        tuple(chosen.department_ids),
        tuple(chosen.document_types),
        tuple(chosen.document_ids),
        chosen.date_from,
        chosen.date_to,
    )
    if chosen.workspace_id:
        async with transaction(request) as db:
            space = await library.own_workspace(db, ctx, chosen.workspace_id)
            narrowed = library.narrow(filters, library.filters_of(space.document_filter))
        if narrowed is None:
            return SearchResponse(items=[], facets={}, next_cursor=None)
        filters = narrowed
    config = Config(rerank=body.mode == "accurate")
    release = reliability.lane("search").take(res.settings.max_concurrent_searches)
    try:
        result = await engine.retrieve(res, ctx, body.query, filters, config, chosen.as_of)
    finally:
        release()

    # Stage times for browsers' developer tools and load tests (no content, only durations).
    response.headers["Server-Timing"] = ", ".join(
        f"{name};dur={ms}" for name, ms in result.timings_ms.items()
    )
    best: dict[UUID, Candidate] = {}
    for candidate in result.candidates:  # already best first
        best.setdefault(candidate.document_id, candidate)
    offset = int(body.cursor or 0)
    page = list(best.values())[offset : offset + body.limit]
    facets: dict[str, dict[str, int]] = {"department": {}, "document_type": {}, "year": {}}
    snippets: dict[UUID, str] = {}
    async with transaction(request) as db:
        if best:
            rows = await db.execute(
                select(
                    Document.document_type,
                    Department.name,
                    func.coalesce(Document.effective_date, func.date(Document.created_at)),
                )
                .outerjoin(Department, Department.id == Document.department_id)
                .where(Document.id.in_(list(best)))
            )
            for kind, department, dated in rows:
                for facet, value in (
                    ("department", department),
                    ("document_type", kind),
                    ("year", str(dated.year)),
                ):
                    if value:
                        facets[facet][value] = facets[facet].get(value, 0) + 1
            terms = queries.keywords(result.query)
            snippets = await search.headlines(db, [c.chunk_id for c in page], terms)
    return SearchResponse(
        items=[
            SearchHit(
                document_id=c.document_id,
                title=c.title,
                snippet=snippets.get(c.chunk_id) or c.content[:240],
                page=c.page_start,
                section=c.section,
                score=round(c.score, 6),
            )
            for c in page
        ],
        facets=facets,
        next_cursor=str(offset + body.limit) if offset + body.limit < len(best) else None,
        degraded=[
            name
            for name, flag in (
                ("vector", result.vector_degraded),
                ("rerank", result.rerank_degraded),
            )
            if flag
        ],
    )
