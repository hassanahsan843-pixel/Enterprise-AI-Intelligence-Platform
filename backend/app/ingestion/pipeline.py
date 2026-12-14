"""Ingestion stages and the runner that makes each one idempotent, retryable and visible.

Each stage reads what it needs from the database or object storage, never from the previous
process, and commits its result, its job record and the message for the next stage in one
transaction. Messages may arrive more than once.
"""

import hashlib
import json
import socket
import tempfile
import time
import uuid
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import reliability
from app.core.db import tenant_session
from app.core.resources import Resources
from app.domain.lifecycle import DocumentStatus as S
from app.domain.lifecycle import transition
from app.domain.principals import document_principals
from app.ingestion import formats, sandbox, services, text
from app.ingestion.chunking import DEFAULT_CHUNKER, ChunkConfig, Draft, count_tokens
from app.ingestion.errors import PermanentError, Rejected
from app.ml import doctype
from app.models.documents import (
    Chunk,
    ChunkEmbeddingBgeM3,
    Document,
    DocumentAcl,
    DocumentArtifact,
    DocumentJob,
    DocumentManifest,
    DocumentVersion,
    EmbeddingCache,
    PiiFinding,
)
from app.models.platform import ModelRegistry, OutboxEvent, TenantSetting
from app.services import audit

log = structlog.get_logger()

MAX_ATTEMPTS = 5
NO_CLIENT = audit.Client(ip=None, user_agent=None, request_id=None)
Apply = Callable[[AsyncSession, Document, DocumentVersion], Awaitable[None]]


@dataclass
class Job:
    res: Resources
    tenant_id: uuid.UUID
    document: Document  # snapshots from the start of the stage; do not modify
    version: DocumentVersion

    @property
    def prefix(self) -> str:
        return f"{self.tenant_id}/{self.document.id}/{self.version.id}"

    async def load(self, stage: str) -> Any:
        bucket = self.res.settings.bucket_derived
        return json.loads(await services.get_bytes(self.res, bucket, f"{self.prefix}/{stage}.json"))

    async def save(self, stage: str, data: Any) -> Apply:
        """Write an artifact at a fixed key, so a re-run overwrites it."""
        body = json.dumps(data, ensure_ascii=False, sort_keys=True).encode()
        key = f"{self.prefix}/{stage}.json"
        await services.put_bytes(self.res, self.res.settings.bucket_derived, key, body)

        async def record(db: AsyncSession, _: Document, version: DocumentVersion) -> None:
            values = {"kind": stage, "sha256": hashlib.sha256(body).hexdigest()}
            await db.execute(
                insert(DocumentArtifact)
                .values(
                    tenant_id=self.tenant_id,
                    document_version_id=version.id,
                    storage_key=key,
                    **values,
                )
                .on_conflict_do_update(
                    index_elements=["document_version_id", "storage_key"], set_=values
                )
            )

        return record


def _both(*steps: Apply) -> Apply:
    async def apply(db: AsyncSession, document: Document, version: DocumentVersion) -> None:
        for step in steps:
            await step(db, document, version)

    return apply


def sync_document_status(document: Document, version: DocumentVersion) -> None:
    """A document with a published version stays searchable while a newer one is processed."""
    if document.status in (S.DELETING, S.DELETED):
        return
    if document.current_version_id is None:
        document.status = version.status
    elif version.status in (S.PUBLISHED, S.FAILED, S.REJECTED):
        document.status = S.PUBLISHED
    else:
        document.status = S.UPDATING


# --- stages --------------------------------------------------------------------------


async def validate(job: Job) -> Apply | None:
    settings = job.res.settings
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "original"
        await services.download(job.res, settings.bucket_originals, job.version.storage_key, path)
        kind = formats.kind_of(f"file.{_kind(job.version)}")
        formats.check_content(path, kind)
        if settings.virus_scan:
            await services.scan(settings, path)
    return None


def _kind(version: DocumentVersion) -> str:
    return next(k for k, mime in formats.MIME_TYPES.items() if mime == version.mime_type)


async def extract(job: Job) -> Apply:
    settings = job.res.settings
    kind = _kind(job.version)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / f"original.{kind}"
        await services.download(job.res, settings.bucket_originals, job.version.storage_key, path)
        if settings.parser_url:
            result = await sandbox.run_remote(
                settings.parser_url,
                kind,
                path,
                settings.ocr_languages,
                settings.parser_timeout_seconds,
            )
        else:
            result = await sandbox.run_parser(
                kind,
                path,
                settings.ocr_languages,
                settings.parser_timeout_seconds,
                settings.parser_memory_mb,
            )
    save = await job.save("extract", result)

    async def apply(db: AsyncSession, document: Document, version: DocumentVersion) -> None:
        version.page_count = result["page_count"]
        version.parser_version = STAGES["extract"].version

    return _both(save, apply)


async def clean(job: Job) -> Apply:
    extracted = await job.load("extract")
    blocks = text.clean(extracted["blocks"], extracted["page_count"])
    if not blocks:
        raise PermanentError("no_text_found")
    return await job.save("clean", {"blocks": blocks})


async def _pii_actions(job: Job) -> list[str]:
    async with tenant_session(job.res.sessions, job.tenant_id) as db:
        value = await db.scalar(
            select(TenantSetting.value).where(TenantSetting.key == "pii_policy")
        )
    return list(value["actions"]) if value else ["block_external_llm"]


async def classify(job: Job) -> Apply:
    blocks = (await job.load("clean"))["blocks"]
    content = "\n".join(b["text"] for b in blocks)
    found = text.find_pii(content)
    actions = await _pii_actions(job) if found else []
    result = {
        "language": text.detect_language(content),
        "private_only": "block_external_llm" in actions,
    }
    save = await job.save("classify", result)

    async def apply(db: AsyncSession, document: Document, version: DocumentVersion) -> None:
        await db.execute(delete(PiiFinding).where(PiiFinding.document_version_id == version.id))
        db.add_all(
            PiiFinding(
                tenant_id=job.tenant_id,
                document_version_id=version.id,
                entity_type=name,
                count=count,
                action_taken=",".join(actions) or "allow",
            )
            for name, count in found.items()
        )
        document.language = str(result["language"])
        # Detection may only narrow access: classification is raised, never lowered.
        if "raise_classification" in actions:
            document.classification = max(document.classification, 2)
        if document.document_type is None:
            # Title rules first; the trained classifier only when it is confident (at 0.7 it
            # made no wrong guess in evaluation: ml/experiments/doctype.json).
            document.document_type = text.guess_document_type(
                document.title, document.title
            ) or doctype.classify(document.title, content)

    return _both(save, apply)


def _embed_text(job: Job, path: list[str], content: str) -> str:
    context = [f"Document: {job.document.title}"]
    if path:
        context.append(f"Section: {' > '.join(path)}")
    if job.document.document_type:
        context.append(f"Type: {job.document.document_type}")
    return f"{' | '.join(context)}\n\n{content}"


async def _measured(job: Job, drafts: list[Draft], config: ChunkConfig) -> list[tuple[Draft, int]]:
    """Count tokens with the embedding model's own tokenizer, and split again any chunk the
    chunker's estimate let grow past the limit (dense numbers, non-Latin scripts)."""
    async with tenant_session(job.res.sessions, job.tenant_id) as db:
        model = await embedding_model(db)
    tokenizer = services.tokenizer_for(job.res.settings, model.model_name)
    limit = config.max_tokens

    async def fit(draft: Draft, real: int, depth: int) -> list[tuple[Draft, int]]:
        if real <= limit:
            return [(draft, real)]
        if depth == 4:
            raise PermanentError("chunk_too_large")
        # Scale this piece's estimate by how far it was off, then measure the new pieces.
        budget = max(8, count_tokens(draft.content) * limit // real - 1)
        block = {
            "type": "paragraph",
            "text": draft.content,
            "page": draft.page_start,
            "level": None,
        }
        pieces = list(DEFAULT_CHUNKER.chunk([block], ChunkConfig(budget, 0)))
        counts = await tokenizer.count([p.content for p in pieces])
        result: list[tuple[Draft, int]] = []
        for piece, count in zip(pieces, counts, strict=True):
            piece.section_path, piece.heading = draft.section_path, draft.heading
            piece.page_start, piece.page_end = draft.page_start, draft.page_end
            piece.chunk_type = draft.chunk_type
            result += await fit(piece, count, depth + 1)
        return result

    measured: list[tuple[Draft, int]] = []
    for draft, real in zip(drafts, await tokenizer.count([d.content for d in drafts]), strict=True):
        measured += await fit(draft, real, 0)
    return measured


async def chunk(job: Job) -> Apply:
    blocks = (await job.load("clean"))["blocks"]
    config = ChunkConfig(job.res.settings.chunk_max_tokens, job.res.settings.chunk_overlap_tokens)
    drafts = list(DEFAULT_CHUNKER.chunk(blocks, config))
    items = []
    for ordinal, (draft, tokens) in enumerate(
        await _measured(job, drafts, config) if drafts else []
    ):
        embed_text = _embed_text(job, draft.section_path, draft.content)
        items.append(
            {
                "ordinal": ordinal,
                "content": draft.content,
                "page_start": draft.page_start,
                "page_end": draft.page_end,
                "section_path": draft.section_path,
                "heading": draft.heading,
                "chunk_type": draft.chunk_type,
                "token_count": tokens,
                "embed_text": embed_text,
                "embed_sha256": hashlib.sha256(embed_text.encode()).hexdigest(),
            }
        )
    save = await job.save("chunk", {"chunks": items})

    async def apply(db: AsyncSession, document: Document, version: DocumentVersion) -> None:
        version.chunker_version = DEFAULT_CHUNKER.version

    return _both(save, apply)


async def embedding_model(db: AsyncSession) -> ModelRegistry:
    model = await db.scalar(
        select(ModelRegistry)
        .where(
            ModelRegistry.purpose == "embedding",
            ModelRegistry.is_default,
            ModelRegistry.status == "active",
        )
        # A tenant's own default wins over the platform one.
        .order_by(ModelRegistry.tenant_id.nulls_last())
        .limit(1)
    )
    if model is None or model.dim is None:
        raise PermanentError("no_embedding_model")
    return model


async def embed(job: Job) -> Apply:
    items = (await job.load("chunk"))["chunks"]
    wanted = {i["embed_sha256"]: i["embed_text"] for i in items}
    async with tenant_session(job.res.sessions, job.tenant_id) as db:
        model = await embedding_model(db)
        cached = set(
            await db.scalars(
                select(EmbeddingCache.text_sha256).where(
                    EmbeddingCache.embedding_model_id == model.id,
                    EmbeddingCache.text_sha256.in_(wanted),
                )
            )
        )
    missing = [sha for sha in wanted if sha not in cached]
    vectors: list[list[float]] = []
    version_name = ""
    if missing:
        embedder = services.embedder_for(job.res.settings, model.model_name)
        vectors, version_name = await services.embed_all(
            embedder, [wanted[sha] for sha in missing], model.dim or 0
        )

    async def apply(db: AsyncSession, document: Document, version: DocumentVersion) -> None:
        if missing:
            await db.execute(
                insert(EmbeddingCache)
                .values(
                    [
                        {
                            "tenant_id": job.tenant_id,
                            "embedding_model_id": model.id,
                            "text_sha256": sha,
                            "embedding": vector,
                        }
                        for sha, vector in zip(missing, vectors, strict=True)
                    ]
                )
                .on_conflict_do_nothing()
            )
        version.embedding_model_version = version_name or f"{model.model_name}@cached"

    return apply


async def _principals(db: AsyncSession, document: Document) -> list[str]:
    rows = await db.execute(
        select(DocumentAcl.principal_type, DocumentAcl.principal_id).where(
            DocumentAcl.document_id == document.id
        )
    )
    return document_principals(document.owner_id, ((kind, ident) for kind, ident in rows))


async def index(job: Job) -> Apply:
    items = (await job.load("chunk"))["chunks"]
    classified = await job.load("classify")

    async def apply(db: AsyncSession, document: Document, version: DocumentVersion) -> None:
        model = await embedding_model(db)
        rows = await db.execute(
            select(EmbeddingCache.text_sha256, EmbeddingCache.embedding).where(
                EmbeddingCache.embedding_model_id == model.id,
                EmbeddingCache.text_sha256.in_([i["embed_sha256"] for i in items]),
            )
        )
        vectors = {sha: vector for sha, vector in rows}
        principals = await _principals(db, document)
        # Replacing everything for the version makes a re-run produce identical rows.
        await db.execute(delete(Chunk).where(Chunk.document_version_id == version.id))
        for item in items:
            chunk_id = uuid.uuid5(version.id, str(item["ordinal"]))
            db.add(
                Chunk(
                    id=chunk_id,
                    tenant_id=job.tenant_id,
                    document_id=document.id,
                    document_version_id=version.id,
                    ordinal=item["ordinal"],
                    content=item["content"],
                    content_hash=hashlib.sha256(item["content"].encode()).hexdigest(),
                    token_count=item["token_count"],
                    page_start=item["page_start"],
                    page_end=item["page_end"],
                    section_path=item["section_path"],
                    heading=item["heading"],
                    chunk_type=item["chunk_type"],
                    meta={
                        "embed_sha256": item["embed_sha256"],
                        "private_only": classified["private_only"],
                    },
                    classification=document.classification,
                    department_id=document.department_id,
                    acl_principals=principals,
                    language=classified["language"],
                )
            )
        await db.flush()
        db.add_all(
            ChunkEmbeddingBgeM3(
                tenant_id=job.tenant_id,
                chunk_id=uuid.uuid5(version.id, str(item["ordinal"])),
                embedding_model_id=model.id,
                embedding=vectors[item["embed_sha256"]],
            )
            for item in items
        )

    return apply


async def quality(job: Job) -> Apply:
    expected = len((await job.load("chunk"))["chunks"])
    async with tenant_session(job.res.sessions, job.tenant_id) as db:
        mine = Chunk.document_version_id == job.version.id
        total = await db.scalar(select(func.count()).select_from(Chunk).where(mine))
        embedded = await db.scalar(
            select(func.count())
            .select_from(Chunk)
            .join(ChunkEmbeddingBgeM3, ChunkEmbeddingBgeM3.chunk_id == Chunk.id)
            .where(mine)
        )
        broken = await db.scalar(
            select(func.count())
            .select_from(Chunk)
            .where(
                mine,
                or_(
                    func.btrim(Chunk.content) == "",
                    Chunk.token_count > job.res.settings.chunk_max_tokens * 2,
                    func.cardinality(Chunk.acl_principals) == 0,
                    Chunk.tsv.is_(None),
                ),
            )
        )
    report = {"chunks": total, "embedded": embedded, "broken": broken, "expected": expected}
    save = await job.save("quality", report)
    if not total or total != expected or embedded != total or broken:
        log.warning("quality_check_failed", **report)
        raise PermanentError("quality_check_failed", json.dumps(report))
    return save


async def publish(job: Job) -> Apply:
    async def apply(db: AsyncSession, document: Document, version: DocumentVersion) -> None:
        current = (
            await db.get(DocumentVersion, document.current_version_id)
            if document.current_version_id
            else None
        )
        version.published_at = func.now()
        if current is not None and current.version_no > version.version_no:
            version.superseded_at = func.now()  # a newer upload finished first
            return
        # One transaction: the new chunks become searchable and the old ones stop.
        await db.execute(
            update(Chunk)
            .where(Chunk.document_id == document.id)
            .values(
                is_active=Chunk.document_version_id == version.id,
                classification=document.classification,
                department_id=document.department_id,
                acl_principals=await _principals(db, document),
            )
        )
        if current is not None and current.id != version.id:
            current.superseded_at = func.now()
        document.current_version_id = version.id
        audit.record(
            db,
            tenant_id=job.tenant_id,
            client=NO_CLIENT,
            actor_type="service",
            action="document.publish",
            resource_type="document",
            resource_id=document.id,
            meta={"version": version.version_no},
        )

    return apply


@dataclass(frozen=True)
class Stage:
    status: S
    run: Callable[[Job], Awaitable[Apply | None]]
    version: str = "1"


STAGES = {
    "validate": Stage(S.VALIDATING, validate),
    "extract": Stage(S.EXTRACTING, extract),
    "clean": Stage(S.CLEANING, clean),
    "classify": Stage(S.CLASSIFYING, classify),
    "chunk": Stage(S.CHUNKING, chunk, DEFAULT_CHUNKER.version),
    "embed": Stage(S.EMBEDDING, embed),
    "index": Stage(S.INDEXING, index),
    "quality": Stage(S.QUALITY_CHECK, quality),
    "publish": Stage(S.QUALITY_CHECK, publish),
}
ORDER = list(STAGES)


def stage_event(tenant_id: uuid.UUID, version_id: uuid.UUID, stage: str) -> OutboxEvent:
    return OutboxEvent(
        tenant_id=tenant_id,
        aggregate_type="document_version",
        aggregate_id=version_id,
        event_type="ingest.stage",
        payload={"version_id": str(version_id), "stage": stage, **reliability.trace_payload()},
    )


# --- runner --------------------------------------------------------------------------


async def _locked(
    db: AsyncSession, version_id: uuid.UUID
) -> tuple[Document, DocumentVersion] | None:
    """Lock the document, then the version: the same order everywhere avoids deadlocks."""
    document_id = await db.scalar(
        select(DocumentVersion.document_id).where(DocumentVersion.id == version_id)
    )
    if document_id is None:
        return None
    document = await db.get(Document, document_id, with_for_update=True)
    version = await db.get(DocumentVersion, version_id, with_for_update=True)
    if document is None or version is None or document.deleted_at is not None:
        return None
    return document, version


def _job_key(version_id: uuid.UUID, name: str) -> str:
    return f"{version_id}:{name}:{STAGES[name].version}"


async def _job_row(db: AsyncSession, version_id: uuid.UUID, name: str) -> DocumentJob | None:
    return await db.scalar(
        select(DocumentJob)
        .where(DocumentJob.idempotency_key == _job_key(version_id, name))
        .with_for_update()
    )


async def run_stage(res: Resources, tenant_id: uuid.UUID, version_id: uuid.UUID, name: str) -> None:
    """Run one stage once. Raising means "deliver this message again later"."""
    stage = STAGES[name]
    started = time.perf_counter()
    async with tenant_session(res.sessions, tenant_id) as db:
        found = await _locked(db, version_id)
        if found is None:
            return
        document, version = found
        row = await _job_row(db, version_id, name)
        if row is not None and row.status in ("succeeded", "dead"):
            return
        if version.status in (S.FAILED, S.REJECTED, S.PUBLISHED):
            return
        if row is None:
            row = DocumentJob(
                tenant_id=tenant_id,
                document_version_id=version_id,
                stage=name,
                stage_version=stage.version,
                idempotency_key=_job_key(version_id, name),
                attempt=0,
            )
            db.add(row)
        row.status, row.attempt = "running", row.attempt + 1
        row.started_at, row.worker_id = func.now(), socket.gethostname()
        attempt = row.attempt
        if version.status != stage.status:
            version.status = transition(S(version.status), stage.status)
        sync_document_status(document, version)

    job = Job(res, tenant_id, document, version)
    try:
        apply = await stage.run(job)
        await _commit(job, name, apply, started)
    except Rejected as exc:
        await _fail(job, name, exc.code, exc.detail, S.REJECTED)
    except PermanentError as exc:
        await _fail(job, name, exc.code, exc.detail, S.FAILED)
    except Exception as exc:
        # Only the exception type is stored: messages can quote document content.
        reason = type(exc).__name__
        log.warning("stage_error", stage=name, attempt=attempt, error=reason)
        if attempt >= MAX_ATTEMPTS:
            await _fail(job, name, "retries_exhausted", reason, S.FAILED)
            return
        async with tenant_session(res.sessions, tenant_id) as db:
            row = await _job_row(db, version_id, name)
            if row is not None and row.status == "running":
                row.status, row.error_code, row.error_detail = "failed", "transient", reason
        raise


async def _commit(job: Job, name: str, apply: Apply | None, started: float) -> None:
    async with tenant_session(job.res.sessions, job.tenant_id) as db:
        found = await _locked(db, job.version.id)
        row = await _job_row(db, job.version.id, name)
        if found is None or row is None or row.status == "succeeded":
            return
        document, version = found
        if apply is not None:
            await apply(db, document, version)
        elapsed = int((time.perf_counter() - started) * 1000)
        row.status, row.finished_at, row.duration_ms = "succeeded", func.now(), elapsed
        row.error_code = row.error_detail = None

        manifest = await db.get(DocumentManifest, version.id)
        if manifest is None:
            manifest = DocumentManifest(
                tenant_id=job.tenant_id, document_version_id=version.id, stages={}
            )
            db.add(manifest)
        entry = {"version": STAGES[name].version, "duration_ms": elapsed}
        manifest.stages = {**(manifest.stages or {}), name: entry}

        if name == "validate":
            version.status = transition(S(version.status), S.QUEUED)
        if name == "publish":
            version.status = transition(S(version.status), S.PUBLISHED)
        else:
            db.add(stage_event(job.tenant_id, version.id, ORDER[ORDER.index(name) + 1]))
        sync_document_status(document, version)
    log.info("stage_done", stage=name, duration_ms=elapsed)


async def _fail(job: Job, name: str, code: str, detail: str, status: S) -> None:
    if status is S.REJECTED:
        await _quarantine(job)
    async with tenant_session(job.res.sessions, job.tenant_id) as db:
        found = await _locked(db, job.version.id)
        if found is None:
            return
        document, version = found
        row = await _job_row(db, job.version.id, name)
        if row is not None:
            row.status = "dead" if code == "retries_exhausted" else "failed"
            row.error_code, row.error_detail = code, detail[:500] or None
            row.finished_at = func.now()
        version.status = transition(S(version.status), status)
        version.error = {"stage": name, "code": code}
        sync_document_status(document, version)
        audit.record(
            db,
            tenant_id=job.tenant_id,
            client=NO_CLIENT,
            actor_type="service",
            action="document.rejected" if status is S.REJECTED else "document.failed",
            resource_type="document",
            resource_id=document.id,
            outcome="denied" if status is S.REJECTED else "error",
            meta={"stage": name, "code": code},
        )
    log.warning("stage_failed", stage=name, code=code)


async def _quarantine(job: Job) -> None:
    settings, key = job.res.settings, job.version.storage_key
    async with job.res.s3() as client:
        # A second delivery finds the object already moved.
        with suppress(client.exceptions.ClientError):
            await client.copy_object(
                Bucket=settings.bucket_quarantine,
                Key=key,
                CopySource={"Bucket": settings.bucket_originals, "Key": key},
            )
            await client.delete_object(Bucket=settings.bucket_originals, Key=key)


# --- deletion ------------------------------------------------------------------------


async def purge_document(res: Resources, tenant_id: uuid.UUID, document_id: uuid.UUID) -> None:
    """Erase a deleted document's files and search data. The document row remains as a
    tombstone for the audit trail. Safe to repeat."""
    settings = res.settings
    async with tenant_session(res.sessions, tenant_id) as db:
        document = await db.get(Document, document_id)
        if document is None or document.deleted_at is None:
            return
        versions = (
            await db.scalars(
                select(DocumentVersion).where(DocumentVersion.document_id == document_id)
            )
        ).all()
        version_ids = [v.id for v in versions]
        originals = sorted({v.storage_key for v in versions})
        derived = list(
            await db.scalars(
                select(DocumentArtifact.storage_key).where(
                    DocumentArtifact.document_version_id.in_(version_ids)
                )
            )
        )
    await services.delete_keys(res, settings.bucket_originals, originals)
    await services.delete_keys(res, settings.bucket_quarantine, originals)
    await services.delete_keys(res, settings.bucket_derived, derived)

    async with tenant_session(res.sessions, tenant_id) as db:
        document = await db.get(Document, document_id, with_for_update=True)
        if document is None or document.status == S.DELETED:
            return
        hashes = list(
            await db.scalars(
                select(Chunk.meta["embed_sha256"].astext).where(Chunk.document_id == document_id)
            )
        )
        await db.execute(delete(EmbeddingCache).where(EmbeddingCache.text_sha256.in_(hashes)))
        await db.execute(delete(Chunk).where(Chunk.document_id == document_id))
        await db.execute(
            delete(DocumentArtifact).where(DocumentArtifact.document_version_id.in_(version_ids))
        )
        document.status = transition(S(document.status), S.DELETED)
        audit.record(
            db,
            tenant_id=tenant_id,
            client=NO_CLIENT,
            actor_type="service",
            action="document.purged",
            resource_type="document",
            resource_id=document_id,
        )
