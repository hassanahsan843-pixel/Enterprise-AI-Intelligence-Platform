"""query -> permission filter -> vector and keyword search -> fusion -> de-duplication ->
reranking -> sufficiency -> context selection."""

import asyncio
import hashlib
import json
import time
import uuid
from datetime import date

import httpx
import structlog

from app.ai import query as queries
from app.ai.retrieval import ranking, search
from app.ai.retrieval.rerank import Reranker, reranker_for
from app.ai.retrieval.types import Candidate, Config, Filters, Result, Source
from app.core import reliability
from app.core.context import Subject
from app.core.db import tenant_session
from app.core.resources import Resources
from app.ingestion import services
from app.ingestion.pipeline import embedding_model
from app.models.platform import TenantSetting

log = structlog.get_logger()
CACHE_SECONDS = 24 * 3600
NO_FILTERS, DEFAULTS = Filters(), Config()


async def _embed(
    res: Resources, tenant_id: uuid.UUID, model: str, version: str, value: str
) -> list[float]:
    # The model version is part of the key: after an upgrade, old query vectors are unusable.
    digest = hashlib.sha256(value.encode()).hexdigest()
    key = f"qemb:{tenant_id}:{model}:{version}:{digest}"
    if cached := await res.redis.get(key):
        result: list[float] = json.loads(cached)
        return result
    vectors, _ = await services.embed_all(
        services.embedder_for(res.settings, model), [value], res.settings.embedding_dim
    )
    await res.redis.set(key, json.dumps(vectors[0]), ex=CACHE_SECONDS)
    return vectors[0]


async def retrieve(
    res: Resources,
    subject: Subject,
    query: str,
    filters: Filters = NO_FILTERS,
    config: Config = DEFAULTS,
    as_of: date | None = None,
    reranker: Reranker | None = None,
) -> Result:
    timings: dict[str, float] = {}
    started = mark = time.perf_counter()

    def lap(name: str) -> None:
        nonlocal mark
        moment = time.perf_counter()
        timings[name] = round((moment - mark) * 1000, 1)
        mark = moment

    day = as_of or date.today()
    async with tenant_session(res.sessions, subject.tenant_id, subject.user_id) as db:
        model = await embedding_model(db)
        glossary = await db.get(TenantSetting, (subject.tenant_id, "glossary"))
        where = await search.conditions(db, subject, filters, day)
    lap("prepare")
    normalized = queries.normalize(query)
    expanded = queries.expand(normalized, glossary.value["terms"] if glossary else {})

    vector_degraded = False

    async def dense() -> search.Hits:
        nonlocal vector_degraded
        if config.strategy == "keyword":
            return []
        try:
            vector = await asyncio.wait_for(
                _embed(res, subject.tenant_id, model.model_name, model.version, expanded),
                res.settings.query_embed_timeout_seconds,
            )
        except (TimeoutError, httpx.HTTPError, reliability.BreakerOpen):
            if config.strategy == "vector":
                raise
            # Keyword search still finds what the words match; say so in the trace.
            log.warning("vector_search_unavailable", exc_info=True)
            vector_degraded = True
            return []
        async with tenant_session(res.sessions, subject.tenant_id, subject.user_id) as db:
            return await search.vector(
                db, model.id, vector, where, config.k_vector, config.ef_search
            )

    async def sparse() -> search.Hits:
        if config.strategy == "vector":
            return []
        async with tenant_session(res.sessions, subject.tenant_id, subject.user_id) as db:
            return await search.keyword(
                db,
                queries.keywords(expanded),
                queries.identifiers(normalized),
                where,
                config.k_keyword,
            )

    dense_hits, sparse_hits = await asyncio.gather(dense(), sparse())
    lap("search")

    if config.fusion == "weighted":
        fused = ranking.weighted(dense_hits, sparse_hits, config.alpha)
    else:
        fused = ranking.rrf([dense_hits, sparse_hits], config.rrf_k)
    best = sorted(fused, key=lambda i: (fused[i], str(i)), reverse=True)
    async with tenant_session(res.sessions, subject.tenant_id, subject.user_id) as db:
        rows = await search.load(db, model.id, best[: config.k_vector], where)
    for rank, (identifier, score) in enumerate(dense_hits, start=1):
        if identifier in rows:
            rows[identifier].vector_rank, rows[identifier].vector_score = rank, score
    for rank, (identifier, score) in enumerate(sparse_hits, start=1):
        if identifier in rows:
            rows[identifier].keyword_rank, rows[identifier].keyword_score = rank, score
    ordered: list[Candidate] = []
    for identifier in best:
        if identifier in rows:
            rows[identifier].fused_score = fused[identifier]
            ordered.append(rows[identifier])
    # Someone who types a document code wants that code, not one that merely looks alike.
    codes = [c.lower() for c in queries.identifiers(normalized)]
    for candidate in ordered:
        searched = f"{candidate.title}\n{candidate.content}".lower()
        candidate.exact = any(code in searched for code in codes)
    ordered = ranking.deduplicate(sorted(ordered, key=lambda c: c.score, reverse=True))
    lap("fusion")

    degraded = False
    scorer = (reranker or reranker_for(res.settings)) if config.rerank else None
    if scorer and ordered:
        head = ordered[: config.rerank_top_n]
        try:
            scores = await scorer.scores(
                normalized,
                [f"{' > '.join(c.section) or c.title}\n{c.content}" for c in head],
            )
        except Exception:  # the fused order is a usable answer; say so in the trace
            log.warning("rerank_failed", exc_info=True)
            degraded = True
        else:
            for candidate, score in zip(head, scores, strict=True):
                candidate.rerank_score = score
            # Unscored candidates stay behind the scored ones.
            ordered = sorted(head, key=lambda c: c.score, reverse=True)
        lap("rerank")

    if ordered and ordered[0].exact:
        sufficient = True
    elif ordered and ordered[0].rerank_score is not None:
        sufficient = ordered[0].rerank_score >= res.settings.rerank_threshold
    else:
        similarity = max((c.vector_score or 0.0 for c in ordered), default=0.0)
        sufficient = similarity >= res.settings.similarity_threshold

    chosen = ranking.select(ordered, config, single_document=len(filters.document_ids) == 1)
    sources = await _expand(res, subject, chosen, where, config.token_budget)
    lap("context")
    timings["total"] = round((time.perf_counter() - started) * 1000, 1)
    return Result(normalized, ordered, sources, sufficient, degraded, timings, vector_degraded)


async def _expand(
    res: Resources,
    subject: Subject,
    chosen: list[Candidate],
    where: list,  # type: ignore[type-arg]
    budget: int,
) -> list[Source]:
    """Give short passages their neighbours from the same section, if the budget allows."""
    spent = sum(c.token_count for c in chosen)
    used = {(c.version_id, c.ordinal) for c in chosen}
    sources = []
    async with tenant_session(res.sessions, subject.tenant_id, subject.user_id) as db:
        for number, item in enumerate(chosen, start=1):
            parts, tokens = {item.ordinal: item.content}, item.token_count
            if item.token_count < res.settings.chunk_max_tokens // 2:
                for ordinal, content, count in await search.neighbours(db, item, where):
                    if (item.version_id, ordinal) not in used and spent + count <= budget:
                        parts[ordinal] = content
                        used.add((item.version_id, ordinal))
                        spent, tokens = spent + count, tokens + count
            text = "\n\n".join(parts[i] for i in sorted(parts))
            sources.append(Source(f"S{number}", item, text, tokens))
    return sources
