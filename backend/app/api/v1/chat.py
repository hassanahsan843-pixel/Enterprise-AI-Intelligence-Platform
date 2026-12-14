"""Chat routes."""

import re
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from uuid6 import uuid7

from app.api.deps import current, resources, transaction
from app.api.v1.common import Cursor, Limit
from app.core.context import RequestContext
from app.core.resources import Resources
from app.models.conversations import (
    Bookmark,
    Conversation,
    ConversationShare,
    Export,
    Feedback,
    Message,
    MessageRetrieval,
    SavedPrompt,
    Workspace,
)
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
from app.services import audit, chat, library, ratelimit, sessions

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
    ctx = current(request)
    async with transaction(request) as db:
        if body.workspace_id:
            await library.own_workspace(db, ctx, body.workspace_id)
        found = Conversation(
            tenant_id=ctx.tenant_id, user_id=ctx.user_id, workspace_id=body.workspace_id
        )
        if body.title:
            found.title = body.title
        db.add(found)
        await db.flush()
        await db.refresh(found)
        return ConversationOut.model_validate(found)


@router.get("/chat/conversations")
async def list_conversations(
    request: Request,
    q: str | None = None,
    cursor: Cursor = None,
    limit: Limit = 50,
    shared: bool = False,
    archived: bool | None = None,
    workspace_id: UUID | None = None,
) -> Page[ConversationOut]:
    """Your own conversations, newest first, or with shared=true those shared with you."""
    ctx = current(request)
    query: Any
    if shared:
        query = library.shared_conversations(ctx)
    else:
        query = select(Conversation).where(
            Conversation.user_id == ctx.user_id, Conversation.deleted_at.is_(None)
        )
    if archived is not None:
        query = query.where(Conversation.archived == archived)
    if workspace_id is not None:
        query = query.where(Conversation.workspace_id == workspace_id)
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
        await library.readable_conversation(db, ctx, conversation_id)
        query = select(Message).where(Message.conversation_id == conversation_id)
        if cursor:
            query = query.where(Message.id > _uuid(cursor))
        rows = (await db.scalars(query.order_by(Message.id).limit(limit + 1))).all()
        items = await chat.message_outs(db, ctx, list(rows[:limit]))
    return Page(items=items, next_cursor=str(items[-1].id) if len(rows) > limit else None)


@router.post("/chat/conversations/{conversation_id}/share", status_code=204, response_model=None)
async def share_conversation(conversation_id: UUID, body: ShareRequest, request: Request) -> None:
    """Read access for a user, group or department. Citations stay subject to each
    reader's own document access: an answer from a document they cannot open is withheld."""
    ctx = current(request)
    async with transaction(request) as db:
        await chat.own_conversation(db, ctx, conversation_id)
        target = await library.share_principal(db, body.principal)
        await db.execute(
            insert(ConversationShare)
            .values(
                tenant_id=ctx.tenant_id,
                conversation_id=conversation_id,
                shared_with_principal=target,
                created_by=ctx.user_id,
            )
            .on_conflict_do_nothing()
        )
        audit.record(
            db,
            tenant_id=ctx.tenant_id,
            actor_user_id=ctx.user_id,
            client=audit.client_of(request),
            action="conversation.share",
            resource_type="conversation",
            resource_id=conversation_id,
            meta={"principal": target},
        )


@router.get("/chat/conversations/{conversation_id}/shares")
async def list_shares(conversation_id: UUID, request: Request) -> list[str]:
    async with transaction(request) as db:
        await chat.own_conversation(db, current(request), conversation_id)
        rows = await db.scalars(
            select(ConversationShare.shared_with_principal)
            .where(ConversationShare.conversation_id == conversation_id)
            .order_by(ConversationShare.shared_with_principal)
        )
        return list(rows)


@router.delete(
    "/chat/conversations/{conversation_id}/shares/{principal}",
    status_code=204,
    response_model=None,
)
async def unshare_conversation(conversation_id: UUID, principal: str, request: Request) -> None:
    ctx = current(request)
    async with transaction(request) as db:
        await chat.own_conversation(db, ctx, conversation_id)
        await db.execute(
            delete(ConversationShare).where(
                ConversationShare.conversation_id == conversation_id,
                ConversationShare.shared_with_principal == principal,
            )
        )


@router.post("/chat/stream", response_class=StreamingResponse)
async def stream_answer(body: ChatStreamRequest, request: Request) -> StreamingResponse:
    """Server-sent events; see docs/api/contract.md. A conversation's workspace narrows
    the search; workspace_id here is accepted only when it matches."""
    if body.attachment_ids:
        raise HTTPException(422, "Attachments are not available yet")
    if body.workspace_id:
        async with transaction(request) as db:
            found = await chat.own_conversation(db, current(request), body.conversation_id)
            if found.workspace_id != body.workspace_id:
                raise HTTPException(422, "The conversation belongs to another workspace")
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
        message = await library.readable_message(db, ctx, message_id)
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
async def regenerate_message(message_id: UUID, request: Request) -> MessageOut:
    """Answer the same question again as a new message. Follow it with
    GET /chat/messages/{id}/events."""
    ctx, res = current(request), resources(request)
    async with transaction(request) as db:
        earlier = await chat.own_message(db, ctx, message_id)
    await ratelimit.hit(
        res.redis,
        "chat",
        (str(ctx.tenant_id), str(ctx.user_id)),
        res.settings.chat_messages_per_minute,
    )
    new_id = await chat.start(
        res,
        ctx,
        audit.client_of(request),
        earlier.conversation_id,
        "",
        f"regenerate:{message_id}:{uuid4()}",
        regenerate=message_id,
    )
    async with transaction(request) as db:
        message = await chat.own_message(db, ctx, new_id)
        return (await chat.message_outs(db, ctx, [message]))[0]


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
async def list_workspaces(
    request: Request, cursor: Cursor = None, limit: Limit = 50
) -> Page[WorkspaceOut]:
    query = select(Workspace).where(Workspace.owner_id == current(request).user_id)
    if cursor:
        query = query.where(Workspace.id > _uuid(cursor))
    async with transaction(request) as db:
        rows = (await db.scalars(query.order_by(Workspace.id).limit(limit + 1))).all()
        items = [WorkspaceOut.model_validate(r) for r in rows[:limit]]
    return Page(items=items, next_cursor=str(items[-1].id) if len(rows) > limit else None)


@router.post("/workspaces", status_code=201)
async def create_workspace(body: WorkspaceWrite, request: Request) -> WorkspaceOut:
    ctx = current(request)
    async with transaction(request) as db:
        found = Workspace(
            tenant_id=ctx.tenant_id,
            owner_id=ctx.user_id,
            name=body.name,
            description=body.description,
            document_filter=library.check_filter(body.document_filter),
        )
        db.add(found)
        await db.flush()
        await db.refresh(found)
        return WorkspaceOut.model_validate(found)


@router.get("/workspaces/{workspace_id}")
async def get_workspace(workspace_id: UUID, request: Request) -> WorkspaceOut:
    async with transaction(request) as db:
        found = await library.own_workspace(db, current(request), workspace_id)
        return WorkspaceOut.model_validate(found)


@router.patch("/workspaces/{workspace_id}")
async def update_workspace(
    workspace_id: UUID, body: WorkspaceWrite, request: Request
) -> WorkspaceOut:
    async with transaction(request) as db:
        found = await library.own_workspace(db, current(request), workspace_id)
        found.name, found.description = body.name, body.description
        found.document_filter = library.check_filter(body.document_filter)
        await db.flush()
        await db.refresh(found)
        return WorkspaceOut.model_validate(found)


@router.delete("/workspaces/{workspace_id}", status_code=204, response_model=None)
async def delete_workspace(workspace_id: UUID, request: Request) -> None:
    """Its conversations are kept, without the workspace's narrowing."""
    async with transaction(request) as db:
        found = await library.own_workspace(db, current(request), workspace_id)
        await db.execute(
            update(Conversation)
            .where(Conversation.workspace_id == found.id)
            .values(workspace_id=None)
        )
        await db.delete(found)


@router.get("/saved-prompts")
async def list_saved_prompts(
    request: Request, cursor: Cursor = None, limit: Limit = 50
) -> Page[SavedPromptOut]:
    """Your own prompts and those shared with your department or the whole tenant."""
    query = library.visible_prompts(current(request))
    if cursor:
        query = query.where(SavedPrompt.id > _uuid(cursor))
    async with transaction(request) as db:
        rows = (await db.scalars(query.order_by(SavedPrompt.id).limit(limit + 1))).all()
        items = [SavedPromptOut.model_validate(r) for r in rows[:limit]]
    return Page(items=items, next_cursor=str(items[-1].id) if len(rows) > limit else None)


@router.post("/saved-prompts", status_code=201)
async def create_saved_prompt(body: SavedPromptWrite, request: Request) -> SavedPromptOut:
    ctx = current(request)
    async with transaction(request) as db:
        found = SavedPrompt(
            tenant_id=ctx.tenant_id,
            owner_id=ctx.user_id,
            title=body.title,
            body=body.body,
            visibility=body.visibility,
        )
        db.add(found)
        await db.flush()
        await db.refresh(found)
        return SavedPromptOut.model_validate(found)


@router.get("/saved-prompts/{saved_prompt_id}")
async def get_saved_prompt(saved_prompt_id: UUID, request: Request) -> SavedPromptOut:
    async with transaction(request) as db:
        found = await library.visible_prompt(db, current(request), saved_prompt_id)
        return SavedPromptOut.model_validate(found)


@router.patch("/saved-prompts/{saved_prompt_id}")
async def update_saved_prompt(
    saved_prompt_id: UUID, body: SavedPromptWrite, request: Request
) -> SavedPromptOut:
    async with transaction(request) as db:
        found = await library.own_prompt(db, current(request), saved_prompt_id)
        found.title, found.body, found.visibility = body.title, body.body, body.visibility
        await db.flush()
        await db.refresh(found)
        return SavedPromptOut.model_validate(found)


@router.delete("/saved-prompts/{saved_prompt_id}", status_code=204, response_model=None)
async def delete_saved_prompt(saved_prompt_id: UUID, request: Request) -> None:
    async with transaction(request) as db:
        await db.delete(await library.own_prompt(db, current(request), saved_prompt_id))


@router.get("/bookmarks")
async def list_bookmarks(
    request: Request, cursor: Cursor = None, limit: Limit = 50
) -> Page[BookmarkOut]:
    """Newest first. A bookmark on a message you can no longer read is left out."""
    ctx = current(request)
    query = (
        select(Bookmark, Message.conversation_id, Message.content)
        .join(Message, Message.id == Bookmark.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Bookmark.user_id == ctx.user_id, library.readable_by(ctx))
    )
    if cursor:
        query = query.where(Bookmark.message_id < _uuid(cursor))
    async with transaction(request) as db:
        rows = (await db.execute(query.order_by(Bookmark.message_id.desc()).limit(limit + 1))).all()
        items = [
            BookmarkOut(
                message_id=b.message_id,
                created_at=b.created_at,
                conversation_id=conversation_id,
                excerpt=content[:200],
            )
            for b, conversation_id, content in rows[:limit]
        ]
    after = str(items[-1].message_id) if len(rows) > limit else None
    return Page(items=items, next_cursor=after)


@router.post("/bookmarks", status_code=201, response_model=None)
async def create_bookmark(body: BookmarkCreate, request: Request) -> None:
    ctx = current(request)
    async with transaction(request) as db:
        await library.readable_message(db, ctx, body.message_id)
        await db.execute(
            insert(Bookmark)
            .values(tenant_id=ctx.tenant_id, user_id=ctx.user_id, message_id=body.message_id)
            .on_conflict_do_nothing()
        )


@router.delete("/bookmarks/{message_id}", status_code=204, response_model=None)
async def delete_bookmark(message_id: UUID, request: Request) -> None:
    ctx = current(request)
    async with transaction(request) as db:
        await db.execute(
            delete(Bookmark).where(
                Bookmark.user_id == ctx.user_id, Bookmark.message_id == message_id
            )
        )


def _export_out(found: Export) -> ExportOut:
    ready = found.status == "ready"
    return ExportOut(
        id=found.id,
        created_at=found.created_at,
        status=found.status,  # type: ignore[arg-type]
        format=found.format,
        download_url=f"/api/v1/exports/{found.id}/download" if ready else None,
    )


@router.post("/exports", status_code=202)
async def create_export(body: ExportCreate, request: Request) -> ExportOut:
    """Conversations and answers are small, so the file is made at once; the 202 contract
    leaves room for doing it in the background later. Reports export through
    GET /workflows/{id}/export."""
    if body.source_type == "report":
        raise HTTPException(422, "Export reports with GET /workflows/{id}/export")
    ctx, res = current(request), resources(request)
    async with transaction(request) as db:
        if body.source_type == "conversation":
            conversation = await library.readable_conversation(db, ctx, body.source_id)
            title = conversation.title
            messages = list(
                await db.scalars(
                    select(Message)
                    .where(Message.conversation_id == conversation.id)
                    .order_by(Message.id)
                    .limit(2000)
                )
            )
        else:
            message = await library.readable_message(db, ctx, body.source_id)
            title, messages = "Answer", [message]
        outs = await chat.message_outs(db, ctx, messages)
    data = library.render(title, outs, body.format)
    export_id = uuid7()
    key = f"{ctx.tenant_id}/{ctx.user_id}/{export_id}.{body.format}"
    async with res.s3() as client:
        await client.put_object(
            Bucket=res.settings.bucket_exports,
            Key=key,
            Body=data,
            ContentType=library.MEDIA_TYPES[body.format],
        )
    async with transaction(request) as db:
        found = Export(
            id=export_id,
            tenant_id=ctx.tenant_id,
            user_id=ctx.user_id,
            source_type=body.source_type,
            source_id=body.source_id,
            format=body.format,
            storage_key=key,
            status="ready",
        )
        db.add(found)
        audit.record(
            db,
            tenant_id=ctx.tenant_id,
            actor_user_id=ctx.user_id,
            client=audit.client_of(request),
            action="export.create",
            resource_type=body.source_type,
            resource_id=body.source_id,
            meta={"format": body.format},
        )
        await db.flush()
        await db.refresh(found)
        return _export_out(found)


async def _own_export(request: Request, export_id: UUID) -> Export:
    async with transaction(request) as db:
        found = await db.scalar(
            select(Export).where(Export.id == export_id, Export.user_id == current(request).user_id)
        )
    if found is None:
        raise HTTPException(404, "Export not found")
    return found


@router.get("/exports/{export_id}")
async def get_export(export_id: UUID, request: Request) -> ExportOut:
    return _export_out(await _own_export(request, export_id))


@router.get("/exports/{export_id}/download", response_class=Response)
async def download_export(export_id: UUID, request: Request) -> Response:
    found = await _own_export(request, export_id)
    if found.status != "ready" or found.storage_key is None:
        raise HTTPException(409, "The export is not ready")
    res = resources(request)
    async with res.s3() as client:
        stored = await client.get_object(Bucket=res.settings.bucket_exports, Key=found.storage_key)
        data = await stored["Body"].read()
    return Response(
        data,
        media_type=library.MEDIA_TYPES[found.format],
        headers={
            "Content-Disposition": f'attachment; filename="export-{found.id}.{found.format}"',
            "Cache-Control": "no-store",
        },
    )
