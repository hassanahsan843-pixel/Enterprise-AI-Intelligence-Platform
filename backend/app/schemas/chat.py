from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import Field

from app.schemas.common import Entity, LongText, Name, Request, Response

MessageStatus = Literal["streaming", "complete", "failed", "cancelled", "abstained"]


class ConversationOut(Entity):
    title: str
    pinned: bool
    archived: bool
    last_message_at: datetime | None


class ConversationCreate(Request):
    title: Name | None = None
    workspace_id: UUID | None = None


class ConversationUpdate(Request):
    title: Name | None = None
    pinned: bool | None = None
    archived: bool | None = None


class CitationOut(Response):
    marker: str
    document_id: UUID
    title: str
    page: int | None
    section: list[str]
    quote: str | None
    verified: bool


class MessageOut(Entity):
    conversation_id: UUID
    role: Literal["user", "assistant", "system", "tool"]
    content: str
    status: MessageStatus
    confidence: str | None
    abstention_reason: str | None
    citations: list[CitationOut] = []


class ChatStreamRequest(Request):
    conversation_id: UUID
    content: str = Field(min_length=1, max_length=4000)
    client_message_id: str = Field(min_length=1, max_length=64)
    workspace_id: UUID | None = None
    attachment_ids: list[UUID] = Field(default=[], max_length=10)


class TraceOut(Response):
    message_id: UUID
    trace_id: str | None
    rewritten_query: str | None
    intent: str | None
    stages: dict[str, Any]


class ShareRequest(Request):
    # A user, group or department id, or a colleague's email address.
    principal: str = Field(
        pattern=r"^((user|group|dept):[0-9a-f-]{36}|email:[^@\s]+@[^@\s]+)$", max_length=320
    )


class FeedbackCreate(Request):
    message_id: UUID
    rating: Literal["up", "down"]
    categories: list[Literal["incorrect", "incomplete", "bad_citation", "harmful", "other"]] = []
    comment: str | None = Field(None, max_length=2000)


class WorkspaceOut(Entity):
    name: str
    description: str | None
    document_filter: dict[str, Any]


class WorkspaceWrite(Request):
    name: Name
    description: str | None = Field(None, max_length=1000)
    document_filter: dict[str, Any] = {}


class SavedPromptOut(Entity):
    title: str
    body: str
    visibility: str


class SavedPromptWrite(Request):
    title: Name
    body: LongText
    visibility: Literal["private", "department", "tenant"] = "private"


class BookmarkOut(Response):
    message_id: UUID
    created_at: datetime
    conversation_id: UUID
    excerpt: str


class BookmarkCreate(Request):
    message_id: UUID


class ExportCreate(Request):
    source_type: Literal["message", "report", "conversation"]
    source_id: UUID
    format: Literal["pdf", "docx", "xlsx", "csv", "md"]


class ExportOut(Entity):
    status: Literal["pending", "ready", "failed"]
    format: str
    download_url: str | None = None


# Server-sent events of POST /chat/stream, documented in docs/api/contract.md.
class AnswerStartEvent(Response):
    message_id: UUID
    conversation_id: UUID
    request_id: str


class StatusEvent(Response):
    stage: Literal["retrieving", "generating", "verifying"]


class RetrievalCompleteEvent(Response):
    source_count: int


class AnswerDeltaEvent(Response):
    text: str


class CitationsEvent(Response):
    citations: list[CitationOut]


class AnswerCompleteEvent(Response):
    status: Literal["answered", "partial", "abstained", "conflict", "cancelled"]
    confidence: str | None
    usage: dict[str, int]
    content: str  # the verified answer


class ErrorEvent(Response):
    code: str
    message: str
    retryable: bool
