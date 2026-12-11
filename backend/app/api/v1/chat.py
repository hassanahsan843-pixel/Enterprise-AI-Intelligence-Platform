"""Chat routes."""

import re
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from app.api.deps import current, resources, transaction
from app.api.v1.common import Cursor, Limit, todo
from app.core.context import RequestContext
from app.core.resources import Resources
from app.models.conversations import Conversation, Feedback, Message, MessageRetrieval
from app.schemas.chat import (
    BookmarkCreate,
    BookmarkOut,
    ChatStreamRequest,
    ConversationCreate,
    ConversationOut,
    ConversationUpdate,
    ExportCreate,
    ExportOut,
    FeedbackCreate,
    MessageOut,
    SavedPromptOut,
    SavedPromptWrite,
    ShareRequest,
    TraceOut,
    WorkspaceOut,
    WorkspaceWrite,
)
from app.schemas.common import Page
from app.services import audit, chat, ratelimit, sessions

router = APIRouter()


def _uuid(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError as exc:
        raise HTTPException(422, "Invalid cursor") from exc


def _events(
    res: Resources, ctx: RequestContext, message_id: UUID, last_id: str = "0"
) -> StreamingResponse:
    return StreamingResponse(
        chat.tail(res, ctx, message_id, last_id),
        media_type="text/event-stream",
        # Proxies must pass each event on at once, uncompressed.
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


@router.post("/chat/conversations", status_code=201)
async def create_conversation(body: ConversationCreate, request: Request) -> ConversationOut:
    if body.workspace_id:
        raise HTTPException(422, "Workspaces are not available yet")
    ctx = current(request)
    async with transaction(request) as db:
        found = Conversation(tenant_id=ctx.tenant_id, user_id=ctx.user_id)
        if body.title:
            found.title = body.title
        db.add(found)
        await db.flush()
        await db.refresh(found)
        return ConversationOut.model_validate(found)


@router.get("/chat/conversations")
async def list_conversations(
    request: Request, q: str | None = None, cursor: Cursor = None, limit: Limit = 50
) -> Page[ConversationOut]:
    """Your own conversations, newest first."""
    query = select(Conversation).where(
        Conversation.user_id == current(request).user_id, Conversation.deleted_at.is_(None)
    )
    if q:
        query = query.where(Conversation.title.icontains(q, autoescape=True))
    if cursor:
        query = query.where(Conversation.id < _uuid(cursor))
    async with transaction(request) as db:
        rows = (await db.scalars(query.order_by(Conversation.id.desc()).limit(limit + 1))).all()
        items = [ConversationOut.model_validate(r) for r in rows[:limit]]
    return Page(items=items, next_cursor=str(items[-1].id) if len(rows) > limit else None)


@router.patch("/chat/conversations/{conversation_id}")
async def update_conversation(
    conversation_id: UUID, body: ConversationUpdate, request: Request
) -> ConversationOut:
    async with transaction(request) as db:
        found = await chat.own_conversation(db, current(request), conversation_id)
        for name, value in body.model_dump(exclude_unset=True).items():
            if value is not None:
                setattr(found, name, value)
        await db.flush()
        await db.refresh(found)
        return ConversationOut.model_validate(found)


@router.delete("/chat/conversations/{conversation_id}", status_code=204, response_model=None)
async def delete_conversation(conversation_id: UUID, request: Request) -> None:
    async with transaction(request) as db:
        found = await chat.own_conversation(db, current(request), conversation_id)
        found.deleted_at = sessions.now()


@router.get("/chat/conversations/{conversation_id}/messages")
async def list_messages(
    conversation_id: UUID, request: Request, cursor: Cursor = None, limit: Limit = 50
) -> Page[MessageOut]:
    """Oldest first."""
    ctx = current(request)
    async with transaction(request) as db:
        await chat.own_conversation(db, ctx, conversation_id)
        query = select(Message).where(Message.conversation_id == conversation_id)
        if cursor:
            query = query.where(Message.id > _uuid(cursor))
        rows = (await db.scalars(query.order_by(Message.id).limit(limit + 1))).all()
        items = await chat.message_outs(db, ctx, list(rows[:limit]))
    return Page(items=items, next_cursor=str(items[-1].id) if len(rows) > limit else None)


@router.post("/chat/conversations/{conversation_id}/share", status_code=204, response_model=None)
async def share_conversation(conversation_id: UUID, body: ShareRequest) -> None:
    todo()


@router.post("/chat/stream", response_class=StreamingResponse)
async def stream_answer(body: ChatStreamRequest, request: Request) -> StreamingResponse:
    """Server-sent events; see docs/api/contract.md."""
    if body.workspace_id or body.attachment_ids:
        raise HTTPException(422, "Workspaces and attachments are not available yet")
    ctx, res = current(request), resources(request)
    await ratelimit.hit(
        res.redis,
        "chat",
        (str(ctx.tenant_id), str(ctx.user_id)),
        res.settings.chat_messages_per_minute,
    )
    message_id = await chat.start(
        res,
        ctx,
        audit.client_of(request),
        body.conversation_id,
        body.content,
        body.client_message_id,
    )
    return _events(res, ctx, message_id)


@router.get("/chat/messages/{message_id}")
async def get_message(message_id: UUID, request: Request) -> MessageOut:
    ctx = current(request)
    async with transaction(request) as db:
        message = await chat.own_message(db, ctx, message_id)
        return (await chat.message_outs(db, ctx, [message]))[0]


@router.get("/chat/messages/{message_id}/events", response_class=StreamingResponse)
async def resume_events(
    message_id: UUID, request: Request, last_event_id: str | None = None
) -> StreamingResponse:
    """Continue an answer after a lost connection, without generating it again."""
    if last_event_id and not re.fullmatch(r"\d{1,20}(-\d{1,20})?", last_event_id):
        raise HTTPException(422, "Invalid event id")
    async with transaction(request) as db:
        await chat.own_message(db, current(request), message_id)
    return _events(resources(request), current(request), message_id, last_event_id or "0")


@router.post("/chat/messages/{message_id}/cancel", status_code=202, response_model=None)
async def cancel_message(message_id: UUID, request: Request) -> None:
    ctx = current(request)
    async with transaction(request) as db:
        await chat.own_message(db, ctx, message_id)
    await chat.cancel(resources(request), ctx.tenant_id, message_id)


@router.post("/chat/messages/{message_id}/regenerate", status_code=202)
async def regenerate_message(message_id: UUID) -> MessageOut:
    todo()


@router.get("/chat/messages/{message_id}/trace")
async def get_trace(message_id: UUID, request: Request) -> TraceOut:
    """How an answer was found. Chunk ids and scores only, no content."""
    async with transaction(request) as db:
        message = await chat.own_message(db, current(request), message_id)
        rows = await db.scalars(
            select(MessageRetrieval)
            .where(MessageRetrieval.message_id == message_id)
            .order_by(MessageRetrieval.stage, MessageRetrieval.rank)
        )
        stages: dict[str, Any] = {}
        for row in rows:
            stages.setdefault(row.stage, []).append(
                {"chunk_id": str(row.chunk_id), "rank": row.rank, "score": row.score}
            )
        return TraceOut(
            message_id=message.id,
            trace_id=message.trace_id,
            rewritten_query=message.rewritten_query,
            intent=message.intent,
            stages=stages,
        )


@router.post("/feedback", status_code=201, response_model=None)
async def create_feedback(body: FeedbackCreate, request: Request) -> None:
    ctx = current(request)
    async with transaction(request) as db:
        message = await chat.own_message(db, ctx, body.message_id)
        if message.role != "assistant":
            raise HTTPException(422, "Only answers can be rated")
        found = await db.scalar(
            select(Feedback).where(
                Feedback.message_id == message.id, Feedback.user_id == ctx.user_id
            )
        )
        if found is None:
            found = Feedback(tenant_id=ctx.tenant_id, message_id=message.id, user_id=ctx.user_id)
            db.add(found)
        found.rating, found.comment = body.rating, body.comment
        found.categories = list(body.categories)


@router.get("/workspaces")
async def list_workspaces(cursor: Cursor = None, limit: Limit = 50) -> Page[WorkspaceOut]:
    todo()


@router.post("/workspaces", status_code=201)
async def create_workspace(body: WorkspaceWrite) -> WorkspaceOut:
    todo()


@router.get("/workspaces/{workspace_id}")
async def get_workspace(workspace_id: UUID) -> WorkspaceOut:
    todo()


@router.patch("/workspaces/{workspace_id}")
async def update_workspace(workspace_id: UUID, body: WorkspaceWrite) -> WorkspaceOut:
    todo()


@router.delete("/workspaces/{workspace_id}", status_code=204, response_model=None)
async def delete_workspace(workspace_id: UUID) -> None:
    todo()


@router.get("/saved-prompts")
async def list_saved_prompts(cursor: Cursor = None, limit: Limit = 50) -> Page[SavedPromptOut]:
    todo()


@router.post("/saved-prompts", status_code=201)
async def create_saved_prompt(body: SavedPromptWrite) -> SavedPromptOut:
    todo()


@router.get("/saved-prompts/{saved_prompt_id}")
async def get_saved_prompt(saved_prompt_id: UUID) -> SavedPromptOut:
    todo()


@router.patch("/saved-prompts/{saved_prompt_id}")
async def update_saved_prompt(saved_prompt_id: UUID, body: SavedPromptWrite) -> SavedPromptOut:
    todo()


@router.delete("/saved-prompts/{saved_prompt_id}", status_code=204, response_model=None)
async def delete_saved_prompt(saved_prompt_id: UUID) -> None:
    todo()


@router.get("/bookmarks")
async def list_bookmarks(cursor: Cursor = None, limit: Limit = 50) -> Page[BookmarkOut]:
    todo()


@router.post("/bookmarks", status_code=201, response_model=None)
async def create_bookmark(body: BookmarkCreate) -> None:
    todo()


@router.delete("/bookmarks/{message_id}", status_code=204, response_model=None)
async def delete_bookmark(message_id: UUID) -> None:
    todo()


@router.post("/exports", status_code=202)
async def create_export(body: ExportCreate) -> ExportOut:
    todo()


@router.get("/exports/{export_id}")
async def get_export(export_id: UUID) -> ExportOut:
    todo()
