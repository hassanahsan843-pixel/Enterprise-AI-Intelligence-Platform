"""Aggregates for the admin console: counts and sums only, never content.

Row-level security limits every query to the caller's tenant.
"""

from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.conversations import Feedback, Message
from app.models.documents import Document, DocumentJob
from app.models.identity import User
from app.models.platform import AuditLog, ModelRegistry, UsageRecord
from app.services import sessions


async def _counts(db: AsyncSession, column: Any, *where: Any) -> dict[str, int]:
    rows = await db.execute(select(column, func.count()).where(*where).group_by(column))
    return {str(key): count for key, count in rows if key is not None}


async def overview(db: AsyncSession) -> dict[str, Any]:
    day = sessions.now() - timedelta(days=1)
    month = sessions.now() - timedelta(days=30)
    answers = (Message.role == "assistant", Message.created_at >= month)
    return {
        "active_users": await db.scalar(
            select(func.count())
            .select_from(User)
            .where(User.status == "active", User.deleted_at.is_(None))
        ),
        "questions_24h": await db.scalar(
            select(func.count())
            .select_from(Message)
            .where(Message.role == "user", Message.created_at >= day)
        ),
        "answers_30d": await _counts(db, Message.status, *answers),
        "p95_latency_ms_30d": await db.scalar(
            select(func.percentile_cont(0.95).within_group(Message.latency_ms)).where(
                *answers, Message.latency_ms.is_not(None)
            )
        ),
        "documents": await _counts(db, Document.status, Document.deleted_at.is_(None)),
        "failed_jobs_24h": await db.scalar(
            select(func.count())
            .select_from(DocumentJob)
            .where(DocumentJob.status.in_(("failed", "dead")), DocumentJob.created_at >= day)
        ),
        "denied_events_24h": await db.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(AuditLog.outcome == "denied", AuditLog.created_at >= day)
        ),
    }


async def cost(db: AsyncSession) -> dict[str, Any]:
    """This calendar month."""
    since = UsageRecord.created_at >= func.date_trunc("month", func.now())
    sums = (
        func.coalesce(func.sum(UsageRecord.input_tokens), 0),
        func.coalesce(func.sum(UsageRecord.output_tokens), 0),
        func.coalesce(func.sum(UsageRecord.cost_usd), 0),
    )
    total = (await db.execute(select(*sums).where(since))).one()
    by_model = await db.execute(
        select(ModelRegistry.model_name, *sums)
        .join(ModelRegistry, ModelRegistry.id == UsageRecord.model_id)
        .where(since)
        .group_by(ModelRegistry.model_name)
    )
    day = func.date_trunc("day", UsageRecord.created_at)
    by_day = await db.execute(select(day, *sums).where(since).group_by(day).order_by(day))

    def row(values: Any) -> dict[str, Any]:
        return {
            "input_tokens": int(values[0]),
            "output_tokens": int(values[1]),
            "cost_usd": float(values[2]),
        }

    return {
        "month": row(total),
        "by_model": [{"model": r[0], **row(r[1:])} for r in by_model],
        "by_day": [{"day": r[0].date().isoformat(), **row(r[1:])} for r in by_day],
    }


async def quality(db: AsyncSession) -> dict[str, Any]:
    """The last 30 days."""
    month = sessions.now() - timedelta(days=30)
    answers = (Message.role == "assistant", Message.created_at >= month)
    return {
        "confidence": await _counts(db, Message.confidence, *answers),
        "abstention_reasons": await _counts(db, Message.abstention_reason, *answers),
        "feedback": await _counts(db, Feedback.rating, Feedback.created_at >= month),
    }
