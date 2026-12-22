from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, field_validator

from app.schemas.common import Entity, LongText, Name, Query, Request, Response

Purpose = Literal["chat", "embedding", "rerank", "classify", "vision", "speech", "judge"]


class ProviderOut(Response):
    id: UUID
    name: str
    configured: bool  # has what it needs to be called


class ModelOut(Entity):
    purpose: Purpose
    provider: str
    platform: bool
    params: dict[str, Any]
    dim: int | None
    cost_input_per_1k: float
    cost_output_per_1k: float
    model_name: str
    version: str
    data_policy: str
    status: str
    is_default: bool


class ModelWrite(Request):
    purpose: Purpose
    provider_id: UUID
    model_name: Name
    version: Name
    params: dict[str, Any] = {}
    dim: int | None = Field(None, gt=0)
    cost_input_per_1k: float = Field(0, ge=0, allow_inf_nan=False)
    cost_output_per_1k: float = Field(0, ge=0, allow_inf_nan=False)
    data_policy: Literal["external_allowed", "private_only"] = "external_allowed"
    status: Literal["candidate", "active", "deprecated"] = "candidate"
    is_default: bool = False

    @field_validator("params")
    @classmethod
    def _known_tier(cls, value: dict[str, Any]) -> dict[str, Any]:
        # A misspelt tier would be ignored silently by routing (app.ai.routing).
        if "tier" in value and value["tier"] not in ("fast", "strong"):
            raise ValueError('tier must be "fast" or "strong"')
        return value


class PromptOut(Entity):
    key: str
    description: str | None
    active_version: int | None


class PromptWrite(Request):
    key: Name
    description: str | None = Field(None, max_length=500)
    body: LongText
    variables_schema: dict[str, Any] = {}


class PromptActivate(Request):
    eval_run_id: UUID


class DatasetOut(Entity):
    name: str
    version: int
    category_counts: dict[str, int]


class EvalCaseIn(Request):
    category: Name
    question: Query
    expected_doc_ids: list[UUID] = Field([], max_length=20)
    expected_answer: str | None = Field(None, max_length=4000)
    must_abstain: bool = False
    persona_user_id: UUID | None = None
    tags: list[Name] = Field([], max_length=20)


class DatasetCreate(Request):
    name: Name
    version: int = Field(ge=1)
    cases: list[EvalCaseIn] = Field(min_length=1, max_length=2000)


class EvalRunRequest(Request):
    dataset_id: UUID
    suite: Literal["retrieval", "generation", "security", "smoke"]
    config: dict[str, Any] = {}


class EvalRunOut(Entity):
    dataset_id: UUID
    status: str
    summary: dict[str, Any] | None
    gate_passed: bool | None


class EvalComparison(Response):
    a: UUID
    b: UUID
    deltas: dict[str, float]


class WorkflowCreate(Request):
    type: Literal["compare", "summarize", "report", "analytics", "contradiction_check"]
    input: dict[str, Any]


class WorkflowOut(Entity):
    type: str
    status: str
    finished_at: datetime | None
    input: dict[str, Any]
    result: dict[str, Any] | None
    error: str | None


class ApprovalOut(Entity):
    run_id: UUID
    reason: str
    status: str


class ApprovalDecision(Request):
    decision: Literal["approve", "reject"]
    comment: str | None = Field(None, max_length=2000)


class MetricsOut(Response):
    values: dict[str, Any]


class AuditLogOut(Entity):
    actor_user_id: UUID | None
    actor_type: str
    action: str
    resource_type: str
    resource_id: str | None
    outcome: str
    request_id: str | None
