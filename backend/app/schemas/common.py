from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class Request(BaseModel):
    """Unknown fields are rejected so typos and smuggled attributes fail loudly."""

    model_config = ConfigDict(extra="forbid")


class Response(BaseModel):
    model_config = ConfigDict(from_attributes=True, protected_namespaces=())


class Entity(Response):
    id: UUID
    created_at: datetime


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None = None


class Problem(BaseModel):
    """RFC 9457 problem details, served as application/problem+json."""

    type: str = "about:blank"
    title: str
    status: int
    detail: str | None = None
    request_id: str
    errors: list[dict[str, object]] | None = None


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
LongText = Annotated[str, StringConstraints(max_length=20_000)]
# Text a person types to be answered or searched: blank after trimming is no question at all.
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Query = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Classification = Annotated[int, Field(ge=0, le=3, description="0 public .. 3 restricted")]
