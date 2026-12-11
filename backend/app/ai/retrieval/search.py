"""The two search branches. Both apply the same permission predicate inside the query, so
a chunk the caller may not read is never fetched."""

import uuid
from collections.abc import Sequence
from datetime import date
from typing import Any

from sqlalchemy import ColumnElement, case, func, literal, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.retrieval.types import Candidate, Filters
from app.core.context import Subject
from app.models.documents import Chunk, ChunkEmbeddingBgeM3, Document, DocumentVersion
from app.services import permissions

Hits = list[tuple[uuid.UUID, float]]


async def conditions(
    db: AsyncSession, subject: Subject, filters: Filters, as_of: date
) -> list[ColumnElement[bool]]:
    clauses = permissions.retrieval_filter(subject, await permissions.load_rules(db), as_of)
    # A policy that is not yet in force must not answer today's question.
    clauses.append(or_(Document.effective_date.is_(None), Document.effective_date <= as_of))
    if filters.department_ids:
        clauses.append(Document.department_id.in_(filters.department_ids))
    if filters.document_types:
        clauses.append(Document.document_type.in_(filters.document_types))
    if filters.document_ids:
        clauses.append(Document.id.in_(filters.document_ids))
    dated = func.coalesce(Document.effective_date, func.date(Document.created_at))
    if filters.date_from:
        clauses.append(dated >= filters.date_from)
    if filters.date_to:
        clauses.append(dated <= filters.date_to)
    return clauses


async def vector(
    db: AsyncSession,
    model_id: uuid.UUID,
    embedding: Sequence[float],
    where: list[ColumnElement[bool]],
    limit: int,
    ef_search: int,
) -> Hits:
    # SET does not take bound parameters; set_config does. The iterative scan keeps recall
    # when the permission filter removes most of the index's first matches.
    await db.execute(
        text(
            "SELECT set_config('hnsw.ef_search', :ef, true), "
            "set_config('hnsw.iterative_scan', 'relaxed_order', true)"
        ),
        {"ef": str(ef_search)},
    )
    distance = ChunkEmbeddingBgeM3.embedding.cosine_distance(list(embedding))
    rows = await db.execute(
        select(Chunk.id, distance)
        .join(ChunkEmbeddingBgeM3, ChunkEmbeddingBgeM3.chunk_id == Chunk.id)
        .join(Document, Document.id == Chunk.document_id)
        .where(ChunkEmbeddingBgeM3.embedding_model_id == model_id, *where)
        .order_by(distance)
        .limit(limit)
    )
    # The relaxed scan may return neighbours slightly out of order.
    return sorted(((r[0], 1 - float(r[1])) for r in rows), key=lambda h: h[1], reverse=True)


def _like(value: str) -> str:
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def text_query(terms: Sequence[str]) -> Any:
    """Match any term, stemmed for English text and verbatim for other languages."""
    joined = " or ".join(terms)
    return func.websearch_to_tsquery(text("'english'::regconfig"), joined).op("||")(
        func.websearch_to_tsquery(text("'simple'::regconfig"), joined)
    )


async def keyword(
    db: AsyncSession,
    terms: Sequence[str],
    identifiers: Sequence[str],
    where: list[ColumnElement[bool]],
    limit: int,
) -> Hits:
    if not terms and not identifiers:
        return []
    query = text_query(terms)
    matches: list[ColumnElement[bool]] = [Chunk.tsv.op("@@")(query)]
    score: Any = func.ts_rank_cd(Chunk.tsv, query, 32)  # 32 keeps it below 1
    for identifier in identifiers:
        pattern = _like(identifier)
        exact = or_(Chunk.content.ilike(pattern), Document.title.ilike(pattern))
        matches.append(exact)
        score = score + case((exact, literal(2.0)), else_=literal(0.0))
    rows = await db.execute(
        select(Chunk.id, score.label("score"))
        .join(Document, Document.id == Chunk.document_id)
        .where(or_(*matches), *where)
        .order_by(text("score DESC"), Chunk.id)
        .limit(limit)
    )
    return [(r[0], float(r[1])) for r in rows]


async def load(
    db: AsyncSession,
    model_id: uuid.UUID,
    ids: Sequence[uuid.UUID],
    where: list[ColumnElement[bool]],
) -> dict[uuid.UUID, Candidate]:
    """Full rows for chosen ids. The permission predicate is applied again."""
    rows = await db.execute(
        select(Chunk, Document.title, DocumentVersion.version_no, ChunkEmbeddingBgeM3.embedding)
        .join(Document, Document.id == Chunk.document_id)
        .join(DocumentVersion, DocumentVersion.id == Chunk.document_version_id)
        .join(ChunkEmbeddingBgeM3, ChunkEmbeddingBgeM3.chunk_id == Chunk.id)
        .where(Chunk.id.in_(ids), ChunkEmbeddingBgeM3.embedding_model_id == model_id, *where)
    )
    return {
        chunk.id: Candidate(
            chunk_id=chunk.id,
            document_id=chunk.document_id,
            version_id=chunk.document_version_id,
            ordinal=chunk.ordinal,
            content=chunk.content,
            content_hash=chunk.content_hash,
            token_count=chunk.token_count,
            section=list(chunk.section_path),
            page_start=chunk.page_start,
            page_end=chunk.page_end,
            title=title,
            version_no=version_no,
            embedding=[float(x) for x in embedding],
        )
        for chunk, title, version_no, embedding in rows
    }


async def neighbours(
    db: AsyncSession, found: Candidate, where: list[ColumnElement[bool]]
) -> list[tuple[int, str, int]]:
    """The chunks before and after, from the same section only."""
    rows = await db.execute(
        select(Chunk.ordinal, Chunk.content, Chunk.token_count, Chunk.section_path)
        .join(Document, Document.id == Chunk.document_id)
        .where(
            Chunk.document_version_id == found.version_id,
            Chunk.ordinal.in_([found.ordinal - 1, found.ordinal + 1]),
            *where,
        )
        .order_by(Chunk.ordinal)
    )
    return [(r[0], r[1], r[2]) for r in rows if list(r[3]) == found.section]


async def headlines(
    db: AsyncSession, ids: Sequence[uuid.UUID], terms: Sequence[str]
) -> dict[uuid.UUID, str]:
    """Short excerpts with matches between ⟦ and ⟧. Plain text: clients must not treat it
    as HTML. Call only with ids that already passed the permission filter."""
    if not ids or not terms:
        return {}
    options = "StartSel=⟦, StopSel=⟧, MaxWords=35, MinWords=15, MaxFragments=1"
    excerpt = func.ts_headline(
        text("'english'::regconfig"), Chunk.content, text_query(terms), options
    )
    rows = await db.execute(select(Chunk.id, excerpt).where(Chunk.id.in_(ids)))
    return {r[0]: r[1] for r in rows}
