import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Index, Numeric, text
from sqlalchemy.dialects.postgresql import JSONB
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


class WorkflowRun(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "workflow_runs"
    __table_args__ = (
        tenant_key(),
        tenant_fk("user_id", "users"),
        one_of("type", "compare", "summarize", "report", "analytics", "contradiction_check"),
        one_of(
            "status",
            "pending",
            "running",
            "waiting_approval",
            "succeeded",
            "failed",
            "cancelled",
        ),
        Index(None, "tenant_id", "user_id"),
    )
    user_id: Mapped[uuid.UUID]
    type: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="pending")
    input: Mapped[dict[str, Any]]
    result: Mapped[dict[str, Any] | None]
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    error: Mapped[str | None]
    finished_at: Mapped[datetime | None]


class Approval(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "approvals"
    __table_args__ = (
        tenant_fk("run_id", "workflow_runs", "CASCADE"),
        one_of("status", "pending", "approved", "rejected"),
        Index(None, "tenant_id", "status"),
    )
    run_id: Mapped[uuid.UUID]
    reason: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="pending")
    decided_by: Mapped[uuid.UUID | None]
    decided_at: Mapped[datetime | None]
    comment: Mapped[str | None]


class BusinessRecord(Base, IdMixin, TenantMixin, CreatedMixin):
    __tablename__ = "business_records"
    __table_args__ = (
        tenant_fk("department_id", "departments", None),
        one_of("dataset", "sales", "expenses", "headcount"),
        Index(None, "tenant_id", "dataset", "period"),
    )
    dataset: Mapped[str]
    department_id: Mapped[uuid.UUID | None]
    period: Mapped[date]
    value: Mapped[Decimal] = mapped_column(Numeric(18, 2))
