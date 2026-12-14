"""Tenant evaluation datasets and runs, from the admin API.

A run asks every question of a dataset as the case's persona (or as the person who started
it), through the same retrieval the chat uses, and scores what comes back against the
documents the case expects. The suites:

- retrieval: recall@5, precision@5, MRR, nDCG@10 and abstention, with a release gate;
- smoke: the first ten cases only, to check that the pipeline answers at all.

Generated answers are scored by the offline suites in evaluation/ (run in CI with a local
model), not here: judging answers needs a model, and an admin page must not start one per
case on the shared server.
"""

import asyncio
import uuid
from datetime import date
from statistics import mean
from typing import Any

import structlog
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.retrieval import engine
from app.core.context import RequestContext
from app.core.db import tenant_session
from app.core.resources import Resources
from app.evaluation import retrieval as metrics
from app.models.documents import Document
from app.models.identity import User
from app.models.platform import EvalCase, EvalDataset, EvalResult, EvalRun
from app.services import permissions, sessions

log = structlog.get_logger()
SUITES = {"retrieval", "smoke"}
GATES = {"recall5": 0.9, "abstained_correctly": 0.9, "unauthorized_docs": 0}


async def create_dataset(
    db: AsyncSession, ctx: RequestContext, name: str, version: int, cases: list[dict[str, Any]]
) -> EvalDataset:
    expected = {d for c in cases for d in c["expected_doc_ids"]}
    found = set(await db.scalars(select(Document.id).where(Document.id.in_(expected))))
    if expected - found:
        raise HTTPException(422, "A case expects a document that does not exist")
    personas = {c["persona_user_id"] for c in cases if c.get("persona_user_id")}
    known = set(await db.scalars(select(User.id).where(User.id.in_(personas))))
    if known != personas:
        raise HTTPException(422, "A case names a persona that does not exist")
    counts: dict[str, int] = {}
    for case in cases:
        counts[case["category"]] = counts.get(case["category"], 0) + 1
    dataset = EvalDataset(
        tenant_id=ctx.tenant_id, name=name, version=version, category_counts=counts
    )
    db.add(dataset)
    await db.flush()
    db.add_all(EvalCase(tenant_id=ctx.tenant_id, dataset_id=dataset.id, **case) for case in cases)
    return dataset


async def own_dataset(db: AsyncSession, ctx: RequestContext, dataset_id: uuid.UUID) -> EvalDataset:
    found = await db.scalar(
        select(EvalDataset).where(
            EvalDataset.id == dataset_id, EvalDataset.tenant_id == ctx.tenant_id
        )
    )
    if found is None:
        raise HTTPException(404, "Dataset not found")
    return found


async def own_run(db: AsyncSession, ctx: RequestContext, run_id: uuid.UUID) -> EvalRun:
    found = await db.scalar(
        select(EvalRun).where(EvalRun.id == run_id, EvalRun.tenant_id == ctx.tenant_id)
    )
    if found is None:
        raise HTTPException(404, "Evaluation run not found")
    return found


def start(res: Resources, ctx: RequestContext, run_id: uuid.UUID) -> None:
    task = asyncio.create_task(execute(res, ctx, run_id))
    res.tasks.add(task)
    task.add_done_callback(res.tasks.discard)


async def execute(res: Resources, starter: RequestContext, run_id: uuid.UUID) -> None:
    def session() -> Any:
        return tenant_session(res.sessions, starter.tenant_id, starter.user_id)

    async with session() as db:
        run = await own_run(db, starter, run_id)
        run.status, run.started_at = "running", sessions.now()
        suite, dataset_id = run.config.get("suite", "retrieval"), run.dataset_id
    try:
        async with session() as db:
            query = select(EvalCase).where(EvalCase.dataset_id == dataset_id).order_by(EvalCase.id)
            cases = list(await db.scalars(query.limit(10) if suite == "smoke" else query))
            personas = {}
            for user_id in {c.persona_user_id for c in cases if c.persona_user_id}:
                user = await db.get(User, user_id)
                if user is not None and user.deleted_at is None:
                    personas[user_id] = await sessions.context_for(
                        db, user, request_id="eval", session_id=uuid.uuid4(), mfa_state="ok"
                    )
        results = [await _score(res, starter, personas, case) for case in cases]
        summary = _summary([r for _, r in results])
        async with session() as db:
            run = await own_run(db, starter, run_id)
            for case, result in results:
                db.add(
                    EvalResult(
                        tenant_id=starter.tenant_id,
                        run_id=run_id,
                        case_id=case.id,
                        retrieved_ids=result.pop("retrieved"),
                        metrics=result,
                    )
                )
            run.summary = summary
            run.gate_passed = (
                summary["recall5"] >= GATES["recall5"]
                and summary["abstained_correctly"] >= GATES["abstained_correctly"]
                and summary["unauthorized_docs"] <= GATES["unauthorized_docs"]
            )
            run.status, run.finished_at = "succeeded", sessions.now()
    except Exception as exc:
        log.exception("evaluation_failed", run_id=str(run_id))
        async with session() as db:
            run = await own_run(db, starter, run_id)
            run.status, run.finished_at = "failed", sessions.now()
            run.summary = {"error": type(exc).__name__}


async def _score(
    res: Resources,
    starter: RequestContext,
    personas: dict[uuid.UUID, RequestContext],
    case: EvalCase,
) -> tuple[EvalCase, dict[str, Any]]:
    who = personas.get(case.persona_user_id) if case.persona_user_id else starter
    if who is None:  # the persona was deleted since the dataset was made
        return case, {"retrieved": [], "skipped": True}
    result = await engine.retrieve(res, who, case.question, as_of=date.today())
    ranked = list(dict.fromkeys(c.document_id for c in result.candidates))
    scored: dict[str, Any] = {
        "retrieved": ranked[:20],
        "abstain": case.must_abstain,
        "sufficient": result.sufficient_evidence,
        "latency_ms": result.timings_ms.get("total", 0.0),
    }
    if case.expected_doc_ids:
        relevant = set(case.expected_doc_ids)
        scored |= {
            "recall5": metrics.recall_at(ranked, relevant, 5),
            "precision5": metrics.precision_at(ranked, relevant, 5),
            "mrr": metrics.reciprocal_rank(ranked, relevant),
            "ndcg10": metrics.ndcg_at(ranked, relevant, 10),
        }
    # Retrieval already filters by the persona's access; count anything that slipped past.
    async with tenant_session(res.sessions, starter.tenant_id, who.user_id) as db:
        readable = await permissions.filter_documents(db, who, ranked)
    scored["unauthorized"] = len(set(ranked) - set(readable))
    return case, scored


def _summary(results: list[dict[str, Any]]) -> dict[str, Any]:
    def average(name: str, rows: list[dict[str, Any]]) -> float:
        values = [r[name] for r in rows if name in r]
        return round(mean(values), 4) if values else 0.0

    scored = [r for r in results if not r.get("skipped")]
    abstain = [r for r in scored if r["abstain"]]
    answerable = [r for r in scored if "recall5" in r]
    latencies = sorted(r["latency_ms"] for r in scored) or [0.0]
    return {
        "cases": len(results),
        "skipped": len(results) - len(scored),
        "recall5": average("recall5", answerable),
        "precision5": average("precision5", answerable),
        "mrr": average("mrr", answerable),
        "ndcg10": average("ndcg10", answerable),
        "abstained_correctly": round(mean(not r["sufficient"] for r in abstain), 4)
        if abstain
        else 1.0,
        "answered_correctly": round(mean(r["sufficient"] for r in answerable), 4)
        if answerable
        else 1.0,
        "unauthorized_docs": sum(r["unauthorized"] for r in scored),
        "p95_ms": latencies[int(0.95 * (len(latencies) - 1))],
    }


def compare(a: dict[str, Any] | None, b: dict[str, Any] | None) -> dict[str, float]:
    """b minus a, for every number both runs have."""
    a, b = a or {}, b or {}
    return {
        k: round(float(b[k]) - float(a[k]), 4)
        for k in sorted(set(a) & set(b))
        if isinstance(a[k], int | float)
        and isinstance(b[k], int | float)
        and not isinstance(a[k], bool)
    }
