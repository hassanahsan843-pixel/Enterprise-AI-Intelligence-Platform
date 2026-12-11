"""Documents, versions, permissions, ingestion bookkeeping and searchable chunks."""

import uuid
from datetime import date, datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Computed,
    ForeignKey,
    Index,
    SmallInteger,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.lifecycle import DocumentStatus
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

STATUSES = tuple(s.value for s in DocumentStatus)

# The embedding table of the default model. A new model gets its own table (and migration),
# so re-embedding is a side-by-side build followed by an atomic switch.
EMBEDDING_DIM = 1024

_TS_CONFIG = "CASE WHEN language = 'en' THEN 'english'::regconfig ELSE 'simple'::regconfig END"
TSV_EXPRESSION = (
    f"setweight(to_tsvector({_TS_CONFIG}, coalesce(heading, '')), 'A') || "
    f"setweight(to_tsvector({_TS_CONFIG}, content), 'B')"
)


class Document(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "documents"
    __table_args__ = (
        tenant_key(),
        tenant_fk("department_id", "departments", None),
        tenant_fk("owner_id", "users", None),
        UniqueConstraint("tenant_id", "source", "source_ref"),
        UniqueConstraint("tenant_id", "display_id"),
        one_of("source", "upload", "sharepoint", "gdrive", "onedrive", "api", "db"),
        one_of("status", *STATUSES),
        Index(None, "tenant_id", "status"),
    )
    display_id: Mapped[str]
    title: Mapped[str]
    source: Mapped[str] = mapped_column(server_default="upload")
    source_ref: Mapped[str | None]
    department_id: Mapped[uuid.UUID | None]
    owner_id: Mapped[uuid.UUID]
    document_type: Mapped[str | None]
    # 0 public, 1 internal, 2 confidential, 3 restricted. Defaults to "internal".
    classification: Mapped[int] = mapped_column(SmallInteger, server_default="1")
    language: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default="uploaded")
    # FK to document_versions is added in migration 0002 (the two tables reference each other).
    current_version_id: Mapped[uuid.UUID | None]
    effective_date: Mapped[date | None]
    expiry_date: Mapped[date | None]
    tags: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    deleted_at: Mapped[datetime | None]


class DocumentVersion(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "document_versions"
    __table_args__ = (
        tenant_key(),
        tenant_fk("document_id", "documents"),
        tenant_fk("uploaded_by", "users", None),
        UniqueConstraint("document_id", "version_no"),
        one_of("status", *STATUSES),
        Index(None, "tenant_id", "sha256"),
    )
    document_id: Mapped[uuid.UUID]
    version_no: Mapped[int]
    sha256: Mapped[str]
    mime_type: Mapped[str]
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    storage_key: Mapped[str]
    uploaded_by: Mapped[uuid.UUID]
    status: Mapped[str] = mapped_column(server_default="uploaded")
    parser_version: Mapped[str | None]
    chunker_version: Mapped[str | None]
    embedding_model_version: Mapped[str | None]
    page_count: Mapped[int | None]
    error: Mapped[dict[str, Any] | None]
    published_at: Mapped[datetime | None]
    superseded_at: Mapped[datetime | None]


class DocumentAcl(Base, IdMixin, TenantMixin, CreatedMixin):
    __tablename__ = "document_acl"
    __table_args__ = (
        tenant_fk("document_id", "documents"),
        UniqueConstraint(
            "document_id",
            "principal_type",
            "principal_id",
            "permission",
            postgresql_nulls_not_distinct=True,
        ),
        one_of("principal_type", "user", "group", "department", "role", "tenant"),
        one_of("permission", "read", "manage"),
    )
    document_id: Mapped[uuid.UUID]
    principal_type: Mapped[str]
    principal_id: Mapped[uuid.UUID | None]  # NULL only for principal_type = 'tenant'
    permission: Mapped[str] = mapped_column(server_default="read")


class DocumentJob(Base, IdMixin, TenantMixin, CreatedMixin):
    __tablename__ = "document_jobs"
    __table_args__ = (
        tenant_fk("document_version_id", "document_versions"),
        one_of("status", "pending", "running", "succeeded", "failed", "dead"),
        Index(None, "tenant_id", "status"),
    )
    document_version_id: Mapped[uuid.UUID]
    stage: Mapped[str]
    stage_version: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="pending")
    attempt: Mapped[int] = mapped_column(server_default="0")
    idempotency_key: Mapped[str] = mapped_column(unique=True)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    duration_ms: Mapped[int | None]
    error_code: Mapped[str | None]
    error_detail: Mapped[str | None]
    worker_id: Mapped[str | None]


class DocumentManifest(Base, TenantMixin, TimestampMixin):
    __tablename__ = "document_manifests"
    __table_args__ = (tenant_fk("document_version_id", "document_versions"),)
    document_version_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    stages: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


class DocumentArtifact(Base, IdMixin, TenantMixin, CreatedMixin):
    __tablename__ = "document_artifacts"
    __table_args__ = (
        tenant_fk("document_version_id", "document_versions"),
        UniqueConstraint("document_version_id", "storage_key"),
    )
    document_version_id: Mapped[uuid.UUID]
    kind: Mapped[str]
    storage_key: Mapped[str]
    sha256: Mapped[str]


class PiiFinding(Base, IdMixin, TenantMixin, CreatedMixin):
    """Types and counts only. Detected values are never stored."""

    __tablename__ = "pii_findings"
    __table_args__ = (tenant_fk("document_version_id", "document_versions"),)
    document_version_id: Mapped[uuid.UUID]
    chunk_id: Mapped[uuid.UUID | None]
    entity_type: Mapped[str]
    count: Mapped[int]
    action_taken: Mapped[str]


class Chunk(Base, IdMixin, TenantMixin, CreatedMixin):
    __tablename__ = "chunks"
    __table_args__ = (
        tenant_key(),
        tenant_fk("document_id", "documents"),
        tenant_fk("document_version_id", "document_versions"),
        tenant_fk("parent_chunk_id", "chunks"),
        UniqueConstraint("document_version_id", "ordinal"),
        one_of("chunk_type", "text", "table", "image_caption", "transcript"),
        Index("ix_chunks_tsv", "tsv", postgresql_using="gin"),
        Index("ix_chunks_acl_principals", "acl_principals", postgresql_using="gin"),
        Index(
            "ix_chunks_content_trgm",
            "content",
            postgresql_using="gin",
            postgresql_ops={"content": "gin_trgm_ops"},
        ),
        Index(None, "tenant_id", "is_active", "classification"),
    )
    document_id: Mapped[uuid.UUID]
    document_version_id: Mapped[uuid.UUID]
    ordinal: Mapped[int]
    parent_chunk_id: Mapped[uuid.UUID | None]
    content: Mapped[str]
    content_hash: Mapped[str]
    token_count: Mapped[int]
    page_start: Mapped[int | None]
    page_end: Mapped[int | None]
    section_path: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    heading: Mapped[str | None]
    chunk_type: Mapped[str] = mapped_column(server_default="text")
    # "metadata" is reserved by SQLAlchemy, so the attribute has a different name.
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", server_default=text("'{}'::jsonb"))
    classification: Mapped[int] = mapped_column(SmallInteger)
    department_id: Mapped[uuid.UUID | None]
    acl_principals: Mapped[list[str]]
    is_active: Mapped[bool] = mapped_column(server_default=text("false"))
    language: Mapped[str] = mapped_column(server_default="en")
    tsv: Mapped[str] = mapped_column(TSVECTOR, Computed(TSV_EXPRESSION, persisted=True))


class ChunkEmbeddingBgeM3(Base, TenantMixin, CreatedMixin):
    __tablename__ = "chunk_embeddings_bge_m3"
    __table_args__ = (
        tenant_fk("chunk_id", "chunks"),
        Index(
            "ix_chunk_embeddings_bge_m3_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )
    chunk_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    embedding_model_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("model_registry.id"), primary_key=True
    )
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))


class EmbeddingCache(Base, TenantMixin, CreatedMixin):
    __tablename__ = "embedding_cache"
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    embedding_model_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("model_registry.id"), primary_key=True
    )
    text_sha256: Mapped[str] = mapped_column(primary_key=True)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))


class ConnectorConfig(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "connector_configs"
    __table_args__ = (tenant_key(), UniqueConstraint("tenant_id", "name"))
    name: Mapped[str]
    kind: Mapped[str]
    config: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    credential_ref: Mapped[str | None]  # secret name, never the secret
    cursor: Mapped[str | None]
    enabled: Mapped[bool] = mapped_column(server_default=text("true"))


class ConnectorSyncRun(Base, IdMixin, TenantMixin, CreatedMixin):
    __tablename__ = "connector_sync_runs"
    __table_args__ = (tenant_fk("connector_id", "connector_configs"),)
    connector_id: Mapped[uuid.UUID]
    status: Mapped[str]
    stats: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    finished_at: Mapped[datetime | None]
