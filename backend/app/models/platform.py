"""AI configuration, evaluation, operations and governance tables."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, Numeric, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import (
    Base,
    CreatedMixin,
    IdMixin,
    SharedMixin,
    TenantMixin,
    TimestampMixin,
    one_of,
    tenant_fk,
)


class ModelProvider(Base, IdMixin, TimestampMixin):
    __tablename__ = "model_providers"
    name: Mapped[str] = mapped_column(unique=True)
    base_url: Mapped[str | None]
    credential_ref: Mapped[str | None]  # secret name, never the key
    enabled: Mapped[bool] = mapped_column(server_default=text("true"))


class ModelRegistry(Base, IdMixin, SharedMixin, TimestampMixin):
    __tablename__ = "model_registry"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "purpose", "model_name", "version", postgresql_nulls_not_distinct=True
        ),
        one_of("purpose", "chat", "embedding", "rerank", "classify", "vision", "speech", "judge"),
        one_of("data_policy", "external_allowed", "private_only"),
        one_of("status", "candidate", "active", "deprecated"),
    )
    purpose: Mapped[str]
    provider_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("model_providers.id"))
    model_name: Mapped[str]
    version: Mapped[str]
    params: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    dim: Mapped[int | None]
    cost_input_per_1k: Mapped[float] = mapped_column(Numeric(14, 6), server_default="0")
    cost_output_per_1k: Mapped[float] = mapped_column(Numeric(14, 6), server_default="0")
    data_policy: Mapped[str] = mapped_column(server_default="external_allowed")
    status: Mapped[str] = mapped_column(server_default="candidate")
    is_default: Mapped[bool] = mapped_column(server_default=text("false"))


class PromptTemplate(Base, IdMixin, SharedMixin, TimestampMixin):
    __tablename__ = "prompt_templates"
    __table_args__ = (UniqueConstraint("tenant_id", "key", postgresql_nulls_not_distinct=True),)
    key: Mapped[str]
    description: Mapped[str | None]


class PromptVersion(Base, IdMixin, SharedMixin, CreatedMixin):
    __tablename__ = "prompt_versions"
    __table_args__ = (
        UniqueConstraint("template_id", "version"),
        one_of("status", "draft", "active", "retired"),
    )
    template_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("prompt_templates.id", ondelete="CASCADE")
    )
    version: Mapped[int]
    body: Mapped[str]
    variables_schema: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    output_schema: Mapped[dict[str, Any] | None]
    status: Mapped[str] = mapped_column(server_default="draft")
    created_by: Mapped[uuid.UUID | None]
    eval_run_id: Mapped[uuid.UUID | None]


class EvalDataset(Base, IdMixin, SharedMixin, CreatedMixin):
    __tablename__ = "eval_datasets"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", "version", postgresql_nulls_not_distinct=True),
    )
    name: Mapped[str]
    version: Mapped[int]
    category_counts: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    storage_key: Mapped[str | None]


class EvalCase(Base, IdMixin, SharedMixin, CreatedMixin):
    __tablename__ = "eval_cases"
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("eval_datasets.id", ondelete="CASCADE"), index=True
    )
    category: Mapped[str]
    question: Mapped[str]
    expected_answer: Mapped[str | None]
    expected_doc_ids: Mapped[list[uuid.UUID]] = mapped_column(server_default=text("'{}'"))
    expected_chunk_ids: Mapped[list[uuid.UUID]] = mapped_column(server_default=text("'{}'"))
    must_abstain: Mapped[bool] = mapped_column(server_default=text("false"))
    persona_user_id: Mapped[uuid.UUID | None]
    language: Mapped[str] = mapped_column(server_default="en")
    tags: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))


class EvalRun(Base, IdMixin, SharedMixin, CreatedMixin):
    __tablename__ = "eval_runs"
    dataset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("eval_datasets.id"))
    config: Mapped[dict[str, Any]]
    git_sha: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default="pending")
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    summary: Mapped[dict[str, Any] | None]
    gate_passed: Mapped[bool | None]


class EvalResult(Base, SharedMixin, CreatedMixin):
    __tablename__ = "eval_results"
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("eval_runs.id", ondelete="CASCADE"), primary_key=True
    )
    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("eval_cases.id", ondelete="CASCADE"), primary_key=True
    )
    retrieved_ids: Mapped[list[uuid.UUID]] = mapped_column(server_default=text("'{}'"))
    metrics: Mapped[dict[str, Any]]
    answer: Mapped[str | None]
    judge_rationale: Mapped[str | None]


class AuditLog(Base, TenantMixin):
    """Append-only, partitioned by month. UPDATE and DELETE are revoked and blocked."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        one_of("actor_type", "user", "service", "agent"),
        one_of("outcome", "allowed", "denied", "error"),
        Index(None, "tenant_id", "created_at"),
        {"postgresql_partition_by": "RANGE (created_at)"},
    )
    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    created_at: Mapped[datetime] = mapped_column(primary_key=True, server_default=text("now()"))
    actor_user_id: Mapped[uuid.UUID | None]
    actor_type: Mapped[str] = mapped_column(server_default="user")
    action: Mapped[str]
    resource_type: Mapped[str]
    resource_id: Mapped[str | None]
    outcome: Mapped[str]
    ip: Mapped[str | None]
    user_agent: Mapped[str | None]
    request_id: Mapped[str | None]
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", server_default=text("'{}'::jsonb"))


class UsageRecord(Base, TenantMixin):
    __tablename__ = "usage_records"
    __table_args__ = (
        Index(None, "tenant_id", "created_at"),
        {"postgresql_partition_by": "RANGE (created_at)"},
    )
    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    created_at: Mapped[datetime] = mapped_column(primary_key=True, server_default=text("now()"))
    user_id: Mapped[uuid.UUID | None]
    department_id: Mapped[uuid.UUID | None]
    message_id: Mapped[uuid.UUID | None]
    purpose: Mapped[str]
    model_id: Mapped[uuid.UUID | None]
    input_tokens: Mapped[int] = mapped_column(server_default="0")
    output_tokens: Mapped[int] = mapped_column(server_default="0")
    cost_usd: Mapped[float] = mapped_column(Numeric(14, 6), server_default="0")


class OutboxEvent(Base, IdMixin, TenantMixin, CreatedMixin):
    __tablename__ = "outbox_events"
    __table_args__ = (
        Index("ix_outbox_unpublished", "created_at", postgresql_where=text("published_at IS NULL")),
    )
    aggregate_type: Mapped[str]
    aggregate_id: Mapped[uuid.UUID]
    event_type: Mapped[str]
    payload: Mapped[dict[str, Any]]
    published_at: Mapped[datetime | None]


class IdempotencyKey(Base, TenantMixin, CreatedMixin):
    __tablename__ = "idempotency_keys"
    __table_args__ = (tenant_fk("user_id", "users"),)
    user_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(primary_key=True)
    request_hash: Mapped[str]
    response: Mapped[dict[str, Any] | None]
    expires_at: Mapped[datetime]


class RetentionPolicy(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "retention_policies"
    __table_args__ = (
        UniqueConstraint("tenant_id", "resource_type"),
        one_of("action", "delete", "anonymize"),
    )
    resource_type: Mapped[str]
    retain_days: Mapped[int]
    action: Mapped[str]


class SystemSetting(Base, TimestampMixin):
    __tablename__ = "system_settings"
    key: Mapped[str] = mapped_column(primary_key=True)
    value: Mapped[dict[str, Any]]


class TenantSetting(Base, TenantMixin, TimestampMixin):
    __tablename__ = "tenant_settings"
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    key: Mapped[str] = mapped_column(primary_key=True)
    value: Mapped[dict[str, Any]]
