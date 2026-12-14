from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import Field

from app.domain.lifecycle import DocumentStatus
from app.schemas.common import Classification, Entity, Name, Request, Response


class DocumentOut(Entity):
    display_id: str
    title: str
    status: DocumentStatus
    classification: int
    document_type: str | None
    department_id: UUID | None
    owner_id: UUID
    effective_date: date | None
    expiry_date: date | None
    tags: list[str]


class DocumentAccepted(Response):
    id: UUID
    version_id: UUID
    status_url: str


class DocumentUpdate(Request):
    title: Name | None = None
    classification: Classification | None = None
    department_id: UUID | None = None
    document_type: Name | None = None
    effective_date: date | None = None
    expiry_date: date | None = None
    tags: list[Name] | None = None


class AclEntry(Request):
    principal_type: Literal["user", "group", "department", "role", "tenant"]
    principal_id: UUID | None = None
    permission: Literal["read", "manage"] = "read"


class AclUpdate(Request):
    entries: list[AclEntry] = Field(max_length=500)


class VersionOut(Entity):
    version_no: int
    status: DocumentStatus
    sha256: str
    mime_type: str
    size_bytes: int
    published_at: datetime | None


class StageOut(Response):
    stage: str
    status: str
    attempt: int
    duration_ms: int | None
    error_code: str | None


class StatusOut(Response):
    status: DocumentStatus
    version_status: DocumentStatus
    error_code: str | None
    stages: list[StageOut]


class PreviewOut(Response):
    page: int
    page_count: int
    text: str


class ConnectorOut(Entity):
    name: str
    kind: str
    enabled: bool
    config: dict[str, Any] = {}
    credential_ref: str | None = None


class ConnectorWrite(Request):
    name: Name
    kind: Literal["folder", "s3", "sharepoint", "gdrive", "onedrive", "api", "db"]
    config: dict[str, Any]
    credential_ref: Name | None = None
    enabled: bool = True


class JobOut(StageOut):
    id: UUID
    document_version_id: UUID


class PipelineStats(Response):
    queued: int
    running: int
    failed: int
    dead: int


class SearchFilters(Request):
    department_ids: list[UUID] = []
    document_types: list[str] = []
    document_ids: list[UUID] = []
    date_from: date | None = None
    date_to: date | None = None
    as_of: date | None = None
    workspace_id: UUID | None = None


class SearchRequest(Request):
    query: str = Field(min_length=1, max_length=2000)
    filters: SearchFilters = SearchFilters()
    mode: Literal["fast", "accurate"] = "accurate"
    limit: int = Field(20, ge=1, le=100)
    cursor: str | None = None


class SearchHit(Response):
    document_id: UUID
    title: str
    snippet: str
    page: int | None
    section: list[str]
    score: float


class SearchResponse(Response):
    items: list[SearchHit]
    facets: dict[str, dict[str, int]]
    next_cursor: str | None = None
    # Parts of search that were unavailable, e.g. "vector" (keywords alone were used).
    degraded: list[str] = []
