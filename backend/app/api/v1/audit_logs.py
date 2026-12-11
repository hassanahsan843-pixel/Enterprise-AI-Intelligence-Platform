"""Reading the audit trail. Newest first."""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import ColumnElement, select, tuple_

from app.api.deps import transaction
from app.api.v1.common import Cursor, Limit
from app.models.platform import AuditLog
from app.schemas.admin import AuditLogOut
from app.schemas.common import Page

router = APIRouter()


async def _list(
    request: Request, cursor: str | None, limit: int, *where: ColumnElement[bool]
) -> Page[AuditLogOut]:
    query = select(AuditLog).where(*where)
    if cursor:
        try:
            moment, identifier = cursor.split("|")
            after = (datetime.fromisoformat(moment), UUID(identifier))
        except ValueError as exc:
            raise HTTPException(422, "Invalid cursor") from exc
        query = query.where(tuple_(AuditLog.created_at, AuditLog.id) < after)
    query = query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit + 1)
    async with transaction(request) as db:
        rows = (await db.scalars(query)).all()
        items = [AuditLogOut.model_validate(r) for r in rows[:limit]]
    more = len(rows) > limit
    return Page(
        items=items,
        next_cursor=f"{items[-1].created_at.isoformat()}|{items[-1].id}" if more else None,
    )


@router.get("/admin/audit-logs")
async def list_audit_logs(
    request: Request, cursor: Cursor = None, limit: Limit = 50
) -> Page[AuditLogOut]:
    return await _list(request, cursor, limit)


@router.get("/admin/security/events")
async def list_security_events(
    request: Request, cursor: Cursor = None, limit: Limit = 50
) -> Page[AuditLogOut]:
    """Refused logins and permission denials."""
    return await _list(request, cursor, limit, AuditLog.outcome == "denied")
