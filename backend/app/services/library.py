"""A user's own things around chat: workspaces, saved prompts, bookmarks, sharing and exports.

Everything here is scoped twice: row-level security keeps it inside the tenant, and each
query names the owner (or the principals a share was made to), so one user never reaches
another's rows by guessing an id.
"""

import csv
import io
import uuid
from datetime import date
from typing import Any

import docx
import openpyxl
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.retrieval.types import Filters
from app.core.context import RequestContext
from app.domain.principals import principal
from app.models.conversations import (
    Conversation,
    ConversationShare,
    Message,
    SavedPrompt,
    Workspace,
)
from app.models.identity import Department, Group, User
from app.schemas.chat import MessageOut

# --- workspaces ----------------------------------------------------------------------


class DocumentFilter(BaseModel):
    """What a workspace narrows its conversations' search to. Narrowing only: it cannot
    reach a document the user could not already read."""

    model_config = ConfigDict(extra="forbid")
    department_ids: list[uuid.UUID] = []
    document_types: list[str] = []
    document_ids: list[uuid.UUID] = []
    date_from: date | None = None
    date_to: date | None = None


def check_filter(value: dict[str, Any]) -> dict[str, Any]:
    try:
        parsed = DocumentFilter.model_validate(value)
    except ValidationError as exc:
        raise HTTPException(422, f"Invalid document filter: {exc.errors()[0]['msg']}") from exc
    if len(parsed.document_ids) > 500 or len(parsed.document_types) > 50:
        raise HTTPException(422, "Invalid document filter: too many values")
    return parsed.model_dump(mode="json", exclude_defaults=True)


def filters_of(value: dict[str, Any] | None) -> Filters:
    if not value:
        return Filters()
    parsed = DocumentFilter.model_validate(value)
    return Filters(
        department_ids=tuple(parsed.department_ids),
        document_types=tuple(parsed.document_types),
        document_ids=tuple(parsed.document_ids),
        date_from=parsed.date_from,
        date_to=parsed.date_to,
    )


def narrow(a: Filters, b: Filters) -> Filters | None:
    """Both narrowings at once, or None when nothing can satisfy both. (An empty tuple
    means "no restriction", so an empty intersection must not become one.)"""

    def both(x: tuple[Any, ...], y: tuple[Any, ...]) -> tuple[Any, ...] | None:
        if not x or not y:
            return x or y
        common = tuple(v for v in x if v in y)
        return common or None

    departments = both(a.department_ids, b.department_ids)
    kinds = both(a.document_types, b.document_types)
    ids = both(a.document_ids, b.document_ids)
    starts = [d for d in (a.date_from, b.date_from) if d]
    ends = [d for d in (a.date_to, b.date_to) if d]
    start, end = max(starts, default=None), min(ends, default=None)
    if departments is None or kinds is None or ids is None or (start and end and start > end):
        return None
    return Filters(departments, kinds, ids, start, end)


async def own_workspace(
    db: AsyncSession, ctx: RequestContext, workspace_id: uuid.UUID
) -> Workspace:
    found = await db.scalar(
        select(Workspace).where(Workspace.id == workspace_id, Workspace.owner_id == ctx.user_id)
    )
    if found is None:
        raise HTTPException(404, "Workspace not found")
    return found


# --- saved prompts -------------------------------------------------------------------


def visible_prompts(ctx: RequestContext) -> Select[Any]:
    """Your own prompts, those shared with the whole tenant, and those shared with your
    department by someone in it."""
    same_department = (
        select(User.id)
        .where(User.id == SavedPrompt.owner_id, User.department_id == ctx.department_id)
        .exists()
    )
    shared = [SavedPrompt.visibility == "tenant"]
    if ctx.department_id is not None:
        shared.append((SavedPrompt.visibility == "department") & same_department)
    return select(SavedPrompt).where(or_(SavedPrompt.owner_id == ctx.user_id, *shared))


async def visible_prompt(
    db: AsyncSession, ctx: RequestContext, prompt_id: uuid.UUID
) -> SavedPrompt:
    found: SavedPrompt | None = await db.scalar(
        visible_prompts(ctx).where(SavedPrompt.id == prompt_id)
    )
    if found is None:
        raise HTTPException(404, "Saved prompt not found")
    return found


async def own_prompt(db: AsyncSession, ctx: RequestContext, prompt_id: uuid.UUID) -> SavedPrompt:
    found = await visible_prompt(db, ctx, prompt_id)
    if found.owner_id != ctx.user_id:
        raise HTTPException(403, "Only the author can change a saved prompt")
    return found


# --- sharing -------------------------------------------------------------------------

_KINDS: dict[str, tuple[str, Any]] = {
    "user": ("user", User),
    "group": ("group", Group),
    "dept": ("department", Department),
}


async def share_principal(db: AsyncSession, value: str) -> str:
    """The principal in the form access checks use. It must exist in this tenant."""
    kind, raw = value.split(":", 1)
    if kind == "email":
        # Tenant-scoped by row-level security: only colleagues are found.
        found = await db.scalar(
            select(User.id).where(
                func.lower(User.email) == raw.lower(),
                User.deleted_at.is_(None),
                User.status == "active",
            )
        )
        if found is None:
            raise HTTPException(422, "Unknown user")
        return principal("user", found)
    name, model = _KINDS[kind]
    identifier = uuid.UUID(raw)
    query = select(model.id).where(model.id == identifier)
    if model is User:
        query = query.where(User.deleted_at.is_(None), User.status == "active")
    if await db.scalar(query) is None:
        raise HTTPException(422, f"Unknown {name}")
    return principal(name, identifier)


def readable_by(ctx: RequestContext) -> Any:
    """A condition on Conversation: your own, or shared with one of your principals."""
    return and_(
        Conversation.deleted_at.is_(None),
        or_(Conversation.user_id == ctx.user_id, _shared_with(ctx)),
    )


def _shared_with(ctx: RequestContext) -> Any:
    return (
        select(ConversationShare.id)
        .where(
            ConversationShare.conversation_id == Conversation.id,
            ConversationShare.shared_with_principal.in_(sorted(ctx.principals)),
        )
        .exists()
    )


async def readable_conversation(
    db: AsyncSession, ctx: RequestContext, conversation_id: uuid.UUID
) -> Conversation:
    """Your own conversation, or one shared with you, a group or your department."""
    found = await db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.deleted_at.is_(None),
            or_(Conversation.user_id == ctx.user_id, _shared_with(ctx)),
        )
    )
    if found is None:
        raise HTTPException(404, "Conversation not found")
    return found


def shared_conversations(ctx: RequestContext) -> Select[Any]:
    return select(Conversation).where(
        Conversation.deleted_at.is_(None), Conversation.user_id != ctx.user_id, _shared_with(ctx)
    )


async def readable_message(db: AsyncSession, ctx: RequestContext, message_id: uuid.UUID) -> Message:
    found = await db.scalar(select(Message).where(Message.id == message_id))
    if found is None:
        raise HTTPException(404, "Message not found")
    try:
        await readable_conversation(db, ctx, found.conversation_id)
    except HTTPException:
        raise HTTPException(404, "Message not found") from None
    return found


# --- exports -------------------------------------------------------------------------

MEDIA_TYPES = {
    "md": "text/markdown; charset=utf-8",
    "csv": "text/csv; charset=utf-8",
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


def _cell(value: str) -> str:
    # A spreadsheet must not run document text as a formula.
    return f"'{value}" if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


def _sources(message: MessageOut) -> list[str]:
    return [
        f"[{c.marker}] {c.title}" + (f", page {c.page}" if c.page else "")
        for c in message.citations
    ]


def render(title: str, messages: list[MessageOut], kind: str) -> bytes:
    """A conversation or one answer, with its sources, in the requested format. What a
    reader may no longer see arrives here already withheld (see chat.message_outs)."""
    buffer = io.BytesIO()
    rows = [(m.role, m.content, "; ".join(_sources(m)), m.created_at.isoformat()) for m in messages]
    if kind == "md":
        lines = [f"# {' '.join(title.split())}", ""]
        for m in messages:
            lines += [f"## {m.role.title()}", "", m.content, ""]
            lines += [f"- {s}" for s in _sources(m)] + ([""] if m.citations else [])
        buffer.write("\n".join(lines).encode())
    elif kind == "csv":
        text = io.StringIO()
        writer = csv.writer(text)
        writer.writerow(["role", "content", "sources", "created_at"])
        writer.writerows([[_cell(v) for v in row] for row in rows])
        buffer.write(text.getvalue().encode())
    elif kind == "xlsx":
        book = openpyxl.Workbook()
        sheet = book.active
        assert sheet is not None  # noqa: S101
        sheet.title = "Conversation"
        sheet.append(["role", "content", "sources", "created_at"])
        for row in rows:
            sheet.append([_cell(v) for v in row])
        book.save(buffer)
    elif kind == "docx":
        document = docx.Document()
        document.add_heading(title, level=0)
        for m in messages:
            document.add_heading(m.role.title(), level=2)
            document.add_paragraph(m.content)
            for source in _sources(m):
                document.add_paragraph(source, style="List Bullet")
        document.save(buffer)
    else:
        _pdf(buffer, title, messages)
    return buffer.getvalue()


def _pdf(buffer: io.BytesIO, title: str, messages: list[MessageOut]) -> None:
    from xml.sax.saxutils import escape

    from reportlab.lib.pagesizes import A4  # type: ignore[import-untyped]
    from reportlab.lib.styles import getSampleStyleSheet  # type: ignore[import-untyped]
    from reportlab.platypus import (  # type: ignore[import-untyped]
        Paragraph,
        SimpleDocTemplate,
        Spacer,
    )

    styles = getSampleStyleSheet()
    # Paragraph reads a small markup language: document text is escaped, never interpreted.
    story: list[Any] = [Paragraph(escape(title), styles["Title"])]
    for m in messages:
        story.append(Paragraph(escape(m.role.title()), styles["Heading3"]))
        for part in m.content.split("\n\n"):
            story.append(Paragraph(escape(part).replace("\n", "<br/>"), styles["BodyText"]))
        for source in _sources(m):
            story.append(Paragraph("&bull; " + escape(source), styles["Italic"]))
        story.append(Spacer(1, 8))
    SimpleDocTemplate(buffer, pagesize=A4, title=title[:200]).build(story)
