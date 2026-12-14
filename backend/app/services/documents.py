"""Accepting uploads and changing documents. Every change updates the search rows in the
same transaction, so access and deletion take effect immediately."""

import hashlib
import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from fastapi import HTTPException, UploadFile
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from uuid6 import uuid7

from app.core import reliability
from app.core.context import RequestContext
from app.core.db import tenant_session
from app.core.resources import Resources
from app.domain.lifecycle import PROCESSING, transition
from app.domain.lifecycle import DocumentStatus as S
from app.domain.principals import document_principals
from app.ingestion import formats, services
from app.ingestion.chunking import DEFAULT_CHUNKER
from app.ingestion.errors import Rejected
from app.ingestion.pipeline import stage_event, sync_document_status
from app.models.documents import Chunk, ChunkEmbeddingBgeM3, Document, DocumentAcl, DocumentVersion
from app.models.identity import Department, Group, Role, TenantQuota, User
from app.models.platform import IdempotencyKey, ModelRegistry, OutboxEvent
from app.schemas.documents import AclEntry, DocumentAccepted
from app.services import audit, permissions, sessions
from app.services.audit import Client

PRINCIPAL_MODELS: dict[str, Any] = {
    "user": User,
    "group": Group,
    "department": Department,
    "role": Role,
}


@dataclass
class NewDocument:
    title: str
    classification: int = 1
    department_id: uuid.UUID | None = None
    document_type: str | None = None
    acl: list[AclEntry] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    effective_date: date | None = None
    expiry_date: date | None = None


def record(
    db: AsyncSession,
    ctx: RequestContext,
    client: Client,
    action: str,
    document_id: uuid.UUID,
    meta: dict[str, Any] | None = None,
) -> None:
    audit.record(
        db,
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        client=client,
        action=action,
        resource_type="document",
        resource_id=document_id,
        meta=meta,
    )


async def readable(
    db: AsyncSession, ctx: RequestContext, document_id: uuid.UUID, lock: bool = False
) -> Document:
    """The document, or 404 whether it is absent, foreign or forbidden."""
    rules = await permissions.load_rules(db)
    query = select(Document).where(
        Document.id == document_id, *permissions.document_filter(ctx, rules)
    )
    document = await db.scalar(query.with_for_update() if lock else query)
    if document is None:
        raise HTTPException(404, "Document not found")
    return document


async def latest_version(db: AsyncSession, document_id: uuid.UUID) -> DocumentVersion:
    version = await db.scalar(
        select(DocumentVersion)
        .where(DocumentVersion.document_id == document_id)
        .order_by(DocumentVersion.version_no.desc())
        .limit(1)
    )
    if version is None:
        raise HTTPException(404, "Document has no versions")
    return version


def check_classification(ctx: RequestContext, level: int) -> None:
    if level > ctx.clearance:
        raise HTTPException(403, "You cannot classify a document above your own clearance")


async def check_references(
    db: AsyncSession, department_id: uuid.UUID | None, entries: Iterable[AclEntry]
) -> None:
    """Every id must name something in this tenant; RLS hides everyone else's."""
    wanted: dict[str, set[uuid.UUID]] = {}
    if department_id:
        wanted.setdefault("department", set()).add(department_id)
    for entry in entries:
        if (entry.principal_type == "tenant") != (entry.principal_id is None):
            raise HTTPException(422, "Every principal except 'tenant' needs an id")
        if entry.principal_id:
            wanted.setdefault(entry.principal_type, set()).add(entry.principal_id)
    for kind, ids in wanted.items():
        model = PRINCIPAL_MODELS[kind]
        found = await db.scalar(select(func.count()).select_from(model).where(model.id.in_(ids)))
        if found != len(ids):
            raise HTTPException(422, f"Unknown {kind}")


async def _check_quota(db: AsyncSession, ctx: RequestContext, size: int, new: bool) -> None:
    quota = await db.get(TenantQuota, ctx.tenant_id)
    if quota is None:
        return
    live = Document.deleted_at.is_(None)
    if new and quota.max_docs is not None:
        count = await db.scalar(select(func.count()).select_from(Document).where(live))
        if (count or 0) >= quota.max_docs:
            raise HTTPException(409, "Document quota reached")
    if quota.storage_limit_gb is not None:
        used = await db.scalar(
            select(func.coalesce(func.sum(DocumentVersion.size_bytes), 0))
            .join(Document, Document.id == DocumentVersion.document_id)
            .where(live)
        )
        if int(used or 0) + size > quota.storage_limit_gb * 1024**3:
            raise HTTPException(409, "Storage quota reached")


async def _digest(file: UploadFile, limit: int) -> tuple[str, int]:
    digest, size = hashlib.sha256(), 0
    while chunk := await file.read(1024 * 1024):
        size += len(chunk)
        if size > limit:
            raise HTTPException(413, "File is too large")
        digest.update(chunk)
    await file.seek(0)
    if not size:
        raise HTTPException(422, "File is empty")
    return digest.hexdigest(), size


async def _replay(
    db: AsyncSession, ctx: RequestContext, key: str, request_hash: str
) -> DocumentAccepted | None:
    row = await db.scalar(
        select(IdempotencyKey).where(
            IdempotencyKey.user_id == ctx.user_id,
            IdempotencyKey.key == key,
            IdempotencyKey.expires_at > sessions.now(),
        )
    )
    if row is None:
        return None
    if row.request_hash != request_hash or row.response is None:
        raise HTTPException(422, "Idempotency-Key was already used for a different request")
    return DocumentAccepted.model_validate(row.response)


async def accept(
    res: Resources,
    ctx: RequestContext,
    client: Client,
    file: UploadFile,
    new: NewDocument | None,
    document_id: uuid.UUID | None = None,
    idempotency_key: str | None = None,
) -> DocumentAccepted:
    """Store an upload as a new document (`new`) or a new version of `document_id`."""
    try:
        kind = formats.kind_of(file.filename or "")
    except Rejected as exc:
        raise HTTPException(415, exc.detail) from exc
    sha256, size = await _digest(file, res.settings.max_upload_bytes)
    request_hash = hashlib.sha256(
        json.dumps([sha256, str(document_id), new.title if new else None]).encode()
    ).hexdigest()

    # Refuse before storing anything.
    async with tenant_session(res.sessions, ctx.tenant_id, ctx.user_id) as db:
        if idempotency_key and (previous := await _replay(db, ctx, idempotency_key, request_hash)):
            return previous
        if new:
            check_classification(ctx, new.classification)
            await check_references(db, new.department_id, new.acl)
        else:
            assert document_id is not None  # noqa: S101
            await _may_add_version(db, ctx, document_id)
        await _check_quota(db, ctx, size, new is not None)
        # Only mention a duplicate the uploader is allowed to see.
        rules = await permissions.load_rules(db)
        duplicate = await db.scalar(
            select(Document.display_id)
            .join(DocumentVersion, DocumentVersion.document_id == Document.id)
            .where(
                DocumentVersion.sha256 == sha256,
                DocumentVersion.status.not_in([S.FAILED, S.REJECTED]),
                *permissions.document_filter(ctx, rules),
            )
            .limit(1)
        )
        if duplicate:
            raise HTTPException(409, f"This file is already stored as {duplicate}")

    target = document_id or uuid7()
    version_id = uuid7()
    key = f"{ctx.tenant_id}/{target}/{version_id}/original"
    async with res.s3() as s3:
        await s3.upload_fileobj(file.file, res.settings.bucket_originals, key)

    result = DocumentAccepted(
        id=target, version_id=version_id, status_url=f"/api/v1/documents/{target}/status"
    )
    try:
        async with tenant_session(res.sessions, ctx.tenant_id, ctx.user_id) as db:
            if new:
                number = 1
                document = Document(
                    id=target,
                    tenant_id=ctx.tenant_id,
                    display_id=f"DOC-{target.hex[-10:].upper()}",
                    title=new.title,
                    owner_id=ctx.user_id,
                    classification=new.classification,
                    department_id=new.department_id,
                    document_type=new.document_type,
                    tags=new.tags,
                    effective_date=new.effective_date,
                    expiry_date=new.expiry_date,
                )
                db.add(document)
                await db.flush()
                db.add_all(_acl_rows(ctx.tenant_id, target, new.acl))
            else:
                document = await _may_add_version(db, ctx, target)
                number = (await latest_version(db, target)).version_no + 1
            version = DocumentVersion(
                id=version_id,
                tenant_id=ctx.tenant_id,
                document_id=target,
                version_no=number,
                sha256=sha256,
                mime_type=formats.MIME_TYPES[kind],
                size_bytes=size,
                storage_key=key,
                uploaded_by=ctx.user_id,
                status=S.UPLOADED,
            )
            db.add(version)
            sync_document_status(document, version)
            db.add(stage_event(ctx.tenant_id, version_id, "validate"))
            record(db, ctx, client, "document.upload", target, {"version": number, "size": size})
            if idempotency_key:
                db.add(
                    IdempotencyKey(
                        tenant_id=ctx.tenant_id,
                        user_id=ctx.user_id,
                        key=idempotency_key,
                        request_hash=request_hash,
                        response=result.model_dump(mode="json"),
                        expires_at=sessions.now() + timedelta(hours=24),
                    )
                )
    except BaseException as exc:
        await services.delete_keys(res, res.settings.bucket_originals, [key])
        if isinstance(exc, IntegrityError):
            raise HTTPException(409, "Conflicts with a concurrent change") from exc
        raise
    return result


async def _may_add_version(
    db: AsyncSession, ctx: RequestContext, document_id: uuid.UUID
) -> Document:
    document = await readable(db, ctx, document_id, lock=True)
    if document.owner_id != ctx.user_id and "documents.manage" not in ctx.permissions:
        raise HTTPException(403, "Only the owner or a document manager can add versions")
    return document


def _acl_rows(
    tenant_id: uuid.UUID, document_id: uuid.UUID, entries: Iterable[AclEntry]
) -> list[DocumentAcl]:
    unique = {(e.principal_type, e.principal_id, e.permission) for e in entries}
    return [
        DocumentAcl(
            tenant_id=tenant_id,
            document_id=document_id,
            principal_type=kind,
            principal_id=identifier,
            permission=permission,
        )
        for kind, identifier, permission in unique
    ]


async def replace_acl(
    db: AsyncSession, ctx: RequestContext, document: Document, entries: list[AclEntry]
) -> None:
    await check_references(db, None, entries)
    await db.execute(delete(DocumentAcl).where(DocumentAcl.document_id == document.id))
    db.add_all(_acl_rows(ctx.tenant_id, document.id, entries))
    principals = document_principals(
        document.owner_id, ((e.principal_type, e.principal_id) for e in entries)
    )
    await db.execute(
        update(Chunk).where(Chunk.document_id == document.id).values(acl_principals=principals)
    )


async def delete_document(db: AsyncSession, ctx: RequestContext, document: Document) -> None:
    document.status = transition(S(document.status), S.DELETING)
    document.deleted_at = sessions.now()
    await db.execute(update(Chunk).where(Chunk.document_id == document.id).values(is_active=False))
    db.add(
        OutboxEvent(
            tenant_id=ctx.tenant_id,
            aggregate_type="document",
            aggregate_id=document.id,
            event_type="document.delete",
            payload={"document_id": str(document.id), **reliability.trace_payload()},
        )
    )


async def _rerun(db: AsyncSession, document: Document, by: uuid.UUID) -> None:
    latest = await latest_version(db, document.id)
    if latest.status not in (S.PUBLISHED, S.FAILED):
        raise HTTPException(409, "The document is still processing or was rejected")
    version = DocumentVersion(
        id=uuid7(),
        tenant_id=document.tenant_id,
        document_id=document.id,
        version_no=latest.version_no + 1,
        sha256=latest.sha256,
        mime_type=latest.mime_type,
        size_bytes=latest.size_bytes,
        storage_key=latest.storage_key,
        uploaded_by=by,
        status=S.UPLOADED,
    )
    db.add(version)
    sync_document_status(document, version)
    db.add(stage_event(document.tenant_id, version.id, "validate"))


async def reprocess(db: AsyncSession, ctx: RequestContext, document: Document) -> None:
    """Run the latest file through the pipeline again as a new version, so the published
    one stays searchable until the new one is ready."""
    await _rerun(db, document, ctx.user_id)


async def stale_documents(db: AsyncSession, tenant_id: uuid.UUID, limit: int) -> list[Document]:
    """Published documents of one tenant whose chunks come from an older chunker or lack
    vectors from the tenant's current default embedding model. Runs with the platform role,
    so every query names the tenant."""
    model = await db.scalar(
        select(ModelRegistry)
        .where(
            ModelRegistry.purpose == "embedding",
            ModelRegistry.is_default,
            ModelRegistry.status == "active",
            or_(ModelRegistry.tenant_id == tenant_id, ModelRegistry.tenant_id.is_(None)),
        )
        .order_by(ModelRegistry.tenant_id.nulls_last())
        .limit(1)
    )
    if model is None:
        return []
    unembedded = (
        select(Chunk.id)
        .where(
            Chunk.document_version_id == DocumentVersion.id,
            ~select(ChunkEmbeddingBgeM3.chunk_id)
            .where(
                ChunkEmbeddingBgeM3.chunk_id == Chunk.id,
                ChunkEmbeddingBgeM3.embedding_model_id == model.id,
            )
            .exists(),
        )
        .exists()
    )
    other = aliased(DocumentVersion)
    busy = (
        select(other.id)
        .where(
            other.document_id == Document.id,
            other.status.in_([S.UPLOADED, S.VALIDATING, *PROCESSING]),
        )
        .exists()
    )
    query = (
        select(Document)
        .join(DocumentVersion, DocumentVersion.id == Document.current_version_id)
        .where(
            Document.tenant_id == tenant_id,
            Document.deleted_at.is_(None),
            DocumentVersion.status == S.PUBLISHED,
            ~busy,
            or_(
                DocumentVersion.chunker_version.is_distinct_from(DEFAULT_CHUNKER.version),
                unembedded,
            ),
        )
        .order_by(Document.id)
        .limit(limit)
        .with_for_update(of=Document, skip_locked=True)
    )
    return list(await db.scalars(query))


async def queue_reindex(db: AsyncSession, document: Document) -> None:
    """A new version from the same file, credited to the document's owner."""
    await _rerun(db, document, document.owner_id)
