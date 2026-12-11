"""Workspaces, conversations, answers, citations, feedback and exports."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, Numeric, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import (
    Base,
    CreatedMixin,
    IdMixin,
    TenantMixin,
    TimestampMixin,
    one_of,
    tenant_fk,
    tenant_key,
)


class Workspace(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "workspaces"
    __table_args__ = (tenant_key(), tenant_fk("owner_id", "users"))
    owner_id: Mapped[uuid.UUID]
    name: Mapped[str]
    description: Mapped[str | None]
    document_filter: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


class Conversation(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "conversations"
    __table_args__ = (
        tenant_key(),
        tenant_fk("user_id", "users"),
        tenant_fk("workspace_id", "workspaces", None),
        Index(None, "tenant_id", "user_id", "last_message_at"),
    )
    user_id: Mapped[uuid.UUID]
    workspace_id: Mapped[uuid.UUID | None]
    title: Mapped[str] = mapped_column(server_default="New conversation")
    summary: Mapped[str | None]
    pinned: Mapped[bool] = mapped_column(server_default=text("false"))
    archived: Mapped[bool] = mapped_column(server_default=text("false"))
    last_message_at: Mapped[datetime | None]
    deleted_at: Mapped[datetime | None]


class ConversationShare(Base, IdMixin, TenantMixin, CreatedMixin):
    __tablename__ = "conversation_shares"
    __table_args__ = (
        tenant_fk("conversation_id", "conversations"),
        tenant_fk("created_by", "users", None),
        UniqueConstraint("conversation_id", "shared_with_principal"),
        one_of("permission", "read"),
    )
    conversation_id: Mapped[uuid.UUID]
    shared_with_principal: Mapped[str]
    permission: Mapped[str] = mapped_column(server_default="read")
    created_by: Mapped[uuid.UUID]


class Message(Base, IdMixin, TenantMixin, CreatedMixin):
    __tablename__ = "messages"
    __table_args__ = (
        tenant_key(),
        tenant_fk("conversation_id", "conversations"),
        UniqueConstraint("conversation_id", "client_message_id"),
        one_of("role", "user", "assistant", "system", "tool"),
        one_of("status", "streaming", "complete", "failed", "cancelled", "abstained"),
        Index(None, "conversation_id", "created_at"),
    )
    conversation_id: Mapped[uuid.UUID]
    client_message_id: Mapped[str | None]
    role: Mapped[str]
    content: Mapped[str] = mapped_column(server_default="")
    status: Mapped[str] = mapped_column(server_default="complete")
    intent: Mapped[str | None]
    rewritten_query: Mapped[str | None]
    model_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("model_registry.id"))
    prompt_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("prompt_versions.id"))
    trace_id: Mapped[str | None]
    latency_ms: Mapped[int | None]
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    cost_usd: Mapped[float | None] = mapped_column(Numeric(14, 6))
    confidence: Mapped[str | None]
    abstention_reason: Mapped[str | None]


class MessageRetrieval(Base, TenantMixin, CreatedMixin):
    __tablename__ = "message_retrievals"
    __table_args__ = (
        tenant_fk("message_id", "messages"),
        tenant_fk("chunk_id", "chunks"),
        one_of("stage", "vector", "keyword", "fused", "reranked", "selected"),
    )
    message_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    chunk_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    stage: Mapped[str] = mapped_column(primary_key=True)
    rank: Mapped[int]
    score: Mapped[float]


class Citation(Base, IdMixin, TenantMixin, CreatedMixin):
    __tablename__ = "citations"
    __table_args__ = (
        tenant_fk("message_id", "messages"),
        tenant_fk("chunk_id", "chunks"),
        tenant_fk("document_id", "documents"),
        tenant_fk("document_version_id", "document_versions"),
        Index(None, "message_id"),
    )
    message_id: Mapped[uuid.UUID]
    chunk_id: Mapped[uuid.UUID]
    document_id: Mapped[uuid.UUID]
    document_version_id: Mapped[uuid.UUID]
    page: Mapped[int | None]
    quote_span: Mapped[str | None]
    marker: Mapped[str]
    verified: Mapped[bool] = mapped_column(server_default=text("false"))
    support_score: Mapped[float | None]


class Feedback(Base, IdMixin, TenantMixin, CreatedMixin):
    __tablename__ = "feedback"
    __table_args__ = (
        tenant_fk("message_id", "messages"),
        tenant_fk("user_id", "users"),
        UniqueConstraint("message_id", "user_id"),
        one_of("rating", "up", "down"),
    )
    message_id: Mapped[uuid.UUID]
    user_id: Mapped[uuid.UUID]
    rating: Mapped[str]
    categories: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    comment: Mapped[str | None]


class SavedPrompt(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "saved_prompts"
    __table_args__ = (
        tenant_fk("owner_id", "users"),
        one_of("visibility", "private", "department", "tenant"),
    )
    owner_id: Mapped[uuid.UUID]
    title: Mapped[str]
    body: Mapped[str]
    variables: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    visibility: Mapped[str] = mapped_column(server_default="private")


class Bookmark(Base, TenantMixin, CreatedMixin):
    __tablename__ = "bookmarks"
    __table_args__ = (tenant_fk("user_id", "users"), tenant_fk("message_id", "messages"))
    user_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    message_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)


class Export(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "exports"
    __table_args__ = (
        tenant_fk("user_id", "users"),
        one_of("source_type", "message", "report", "conversation"),
        one_of("format", "pdf", "docx", "xlsx", "csv", "md"),
        one_of("status", "pending", "ready", "failed"),
    )
    user_id: Mapped[uuid.UUID]
    source_type: Mapped[str]
    source_id: Mapped[uuid.UUID]
    format: Mapped[str]
    storage_key: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default="pending")
