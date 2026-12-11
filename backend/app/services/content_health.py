"""Expired and expiring documents, for the people who maintain the knowledge base."""

from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import RequestContext
from app.models.documents import Document
from app.services import permissions, sessions

SOON_DAYS = 30


async def report(db: AsyncSession, ctx: RequestContext) -> dict[str, Any]:
    """Only documents the caller can read are listed."""
    today = sessions.now().date()
    live = (Document.deleted_at.is_(None), Document.status == "published")
    expiring = list(
        await db.scalars(
            select(Document)
            .where(*live, Document.expiry_date <= today + timedelta(days=SOON_DAYS))
            .order_by(Document.expiry_date)
            .limit(500)
        )
    )
    readable = await permissions.filter_documents(db, ctx, [d.id for d in expiring])
    stale = [
        {
            "id": str(d.id),
            "title": d.title,
            "expiry_date": d.expiry_date.isoformat(),
            "expired": d.expiry_date < today,
        }
        for d in expiring
        if d.id in readable and d.expiry_date is not None
    ]
    return {"expiring": stale}
