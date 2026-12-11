"""Organization, identity and access-control tables."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    ForeignKey,
    Index,
    Numeric,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import CITEXT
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
    tenant_key,
)


class Tenant(Base, IdMixin, TimestampMixin):
    __tablename__ = "tenants"
    __table_args__ = (
        one_of("status", "active", "suspended"),
        one_of("isolation_mode", "shared", "dedicated_db"),
    )
    slug: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="active")
    plan: Mapped[str] = mapped_column(server_default="standard")
    data_region: Mapped[str] = mapped_column(server_default="default")
    isolation_mode: Mapped[str] = mapped_column(server_default="shared")
    settings: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


class TenantQuota(Base, TimestampMixin):
    __tablename__ = "tenant_quotas"
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    monthly_token_limit: Mapped[int | None] = mapped_column(BigInteger)
    monthly_cost_limit_usd: Mapped[float | None] = mapped_column(Numeric(14, 6))
    storage_limit_gb: Mapped[int | None]
    max_users: Mapped[int | None]
    max_docs: Mapped[int | None]
    requests_per_minute: Mapped[int | None]


class Department(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "departments"
    __table_args__ = (
        tenant_key(),
        tenant_fk("parent_id", "departments", None),
        UniqueConstraint("tenant_id", "code"),
    )
    name: Mapped[str]
    code: Mapped[str]
    parent_id: Mapped[uuid.UUID | None]


class User(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "users"
    __table_args__ = (
        tenant_key(),
        tenant_fk("department_id", "departments", None),
        UniqueConstraint("tenant_id", "email"),
        one_of("status", "active", "disabled", "invited"),
    )
    email: Mapped[str] = mapped_column(CITEXT)
    display_name: Mapped[str]
    password_hash: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default="invited")
    department_id: Mapped[uuid.UUID | None]
    clearance_level: Mapped[int] = mapped_column(SmallInteger, server_default="1")
    locale: Mapped[str] = mapped_column(server_default="en")
    mfa_enabled: Mapped[bool] = mapped_column(server_default=text("false"))
    external_idp_subject: Mapped[str | None] = mapped_column(unique=True)
    last_login_at: Mapped[datetime | None]
    deleted_at: Mapped[datetime | None]
    preferences: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


class UserMfa(Base, TenantMixin, TimestampMixin):
    __tablename__ = "user_mfa"
    __table_args__ = (tenant_fk("user_id", "users"),)
    user_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    totp_secret_enc: Mapped[str | None]
    recovery_code_hashes: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    webauthn_credentials: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    last_totp_step: Mapped[int | None] = mapped_column(BigInteger)


class UserSession(Base, IdMixin, TenantMixin, CreatedMixin):
    __tablename__ = "sessions"
    __table_args__ = (
        tenant_fk("user_id", "users"),
        Index(None, "user_id"),
        one_of("mfa_state", "ok", "verify", "enroll"),
    )
    user_id: Mapped[uuid.UUID]
    refresh_token_hash: Mapped[str] = mapped_column(unique=True)
    user_agent: Mapped[str | None]
    ip: Mapped[str | None] = mapped_column(String(64))
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]
    mfa_state: Mapped[str] = mapped_column(server_default="ok")


class PasswordResetToken(Base, IdMixin, TenantMixin, CreatedMixin):
    __tablename__ = "password_reset_tokens"
    __table_args__ = (tenant_fk("user_id", "users"),)
    user_id: Mapped[uuid.UUID]
    token_hash: Mapped[str] = mapped_column(unique=True)
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]


class Group(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "groups"
    __table_args__ = (
        tenant_key(),
        UniqueConstraint("tenant_id", "name"),
        one_of("source", "local", "idp"),
    )
    name: Mapped[str]
    source: Mapped[str] = mapped_column(server_default="local")


class GroupMember(Base, TenantMixin, CreatedMixin):
    __tablename__ = "group_members"
    __table_args__ = (tenant_fk("group_id", "groups"), tenant_fk("user_id", "users"))
    group_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)


class IdpGroupMapping(Base, IdMixin, TenantMixin, CreatedMixin):
    __tablename__ = "idp_group_mappings"
    __table_args__ = (
        tenant_fk("group_id", "groups"),
        UniqueConstraint("tenant_id", "idp_group", "group_id"),
    )
    idp_group: Mapped[str]
    group_id: Mapped[uuid.UUID]


class Project(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "projects"
    __table_args__ = (tenant_key(), UniqueConstraint("tenant_id", "code"))
    name: Mapped[str]
    code: Mapped[str]


class ProjectMember(Base, TenantMixin, CreatedMixin):
    __tablename__ = "project_members"
    __table_args__ = (tenant_fk("project_id", "projects"), tenant_fk("user_id", "users"))
    project_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    role: Mapped[str] = mapped_column(server_default="member")


class Role(Base, IdMixin, SharedMixin, TimestampMixin):
    __tablename__ = "roles"
    # NULLS NOT DISTINCT: system role names (tenant_id NULL) must be unique too.
    __table_args__ = (UniqueConstraint("tenant_id", "name", postgresql_nulls_not_distinct=True),)
    name: Mapped[str]
    description: Mapped[str | None]


class Permission(Base, IdMixin):
    __tablename__ = "permissions"
    code: Mapped[str] = mapped_column(unique=True)
    description: Mapped[str]


class RolePermission(Base, SharedMixin):
    __tablename__ = "role_permissions"
    role_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True
    )
    permission_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True
    )


class UserRole(Base, IdMixin, TenantMixin, CreatedMixin):
    __tablename__ = "user_roles"
    __table_args__ = (
        tenant_fk("user_id", "users"),
        tenant_fk("scope_department_id", "departments"),
        UniqueConstraint(
            "user_id", "role_id", "scope_department_id", postgresql_nulls_not_distinct=True
        ),
    )
    user_id: Mapped[uuid.UUID]
    role_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"))
    scope_department_id: Mapped[uuid.UUID | None]


class AccessPolicy(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "access_policies"
    __table_args__ = (one_of("effect", "allow", "deny"),)
    name: Mapped[str]
    effect: Mapped[str]
    resource_type: Mapped[str]
    condition: Mapped[dict[str, Any]]
    priority: Mapped[int] = mapped_column(server_default="100")
    enabled: Mapped[bool] = mapped_column(server_default=text("true"))


class ApiKey(Base, IdMixin, TenantMixin, CreatedMixin):
    __tablename__ = "api_keys"
    __table_args__ = (tenant_fk("created_by", "users", None),)
    name: Mapped[str]
    key_hash: Mapped[str] = mapped_column(unique=True)
    scopes: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    created_by: Mapped[uuid.UUID]
    expires_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]
