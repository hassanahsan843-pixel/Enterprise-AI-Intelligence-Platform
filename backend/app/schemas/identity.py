from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import EmailStr, Field, SecretStr

from app.schemas.common import Classification, Entity, Name, Request, Response

Password = SecretStr


class LoginRequest(Request):
    tenant_slug: Name
    email: EmailStr
    password: Password = Field(max_length=128)


class LoginResponse(Response):
    mfa_required: bool = False
    mfa_state: Literal["ok", "verify", "enroll"] = "ok"
    csrf_token: str | None = None


class MfaVerifyRequest(Request):
    code: str = Field(min_length=6, max_length=32)


class MfaEnrollResponse(Response):
    otpauth_uri: str
    recovery_codes: list[str]


class ForgotPasswordRequest(Request):
    tenant_slug: Name
    email: EmailStr


class ResetPasswordRequest(Request):
    token: str = Field(max_length=256)
    new_password: Password = Field(min_length=12, max_length=128)


class SessionOut(Entity):
    user_agent: str | None
    ip: str | None
    last_seen_at: datetime
    current: bool = False


class MeOut(Response):
    id: UUID
    tenant_id: UUID
    email: EmailStr
    display_name: str
    roles: list[str]
    permissions: list[str]
    department_id: UUID | None
    clearance_level: int
    locale: str
    mfa_state: Literal["ok", "verify", "enroll"]
    mfa_enabled: bool = False
    preferences: dict[str, Any]


class PreferencesUpdate(Request):
    locale: str | None = Field(None, max_length=10)
    theme: Literal["light", "dark", "system"] | None = None
    default_workspace_id: UUID | None = None


class UserOut(Entity):
    email: EmailStr
    display_name: str
    status: str
    department_id: UUID | None
    clearance_level: int


class UserCreate(Request):
    email: EmailStr
    display_name: Name
    department_id: UUID | None = None
    clearance_level: Classification = 1
    role_ids: list[UUID] = []


class UserUpdate(Request):
    display_name: Name | None = None
    status: Literal["active", "disabled"] | None = None
    department_id: UUID | None = None
    clearance_level: Classification | None = None
    role_ids: list[UUID] | None = None


class RoleOut(Entity):
    name: str
    description: str | None
    system: bool
    permissions: list[str]


class RoleWrite(Request):
    name: Name
    description: str | None = Field(None, max_length=500)
    permissions: list[str]


class DepartmentOut(Entity):
    name: str
    code: str
    parent_id: UUID | None


class DepartmentWrite(Request):
    name: Name
    code: Name
    parent_id: UUID | None = None


class GroupOut(Entity):
    name: str
    source: str


class GroupWrite(Request):
    name: Name
    member_ids: list[UUID] = []


class PolicyOut(Entity):
    name: str
    effect: str
    resource_type: str
    condition: dict[str, Any]
    priority: int
    enabled: bool


class PolicyWrite(Request):
    name: Name
    effect: Literal["allow", "deny"]
    resource_type: Literal["document"]
    condition: dict[str, Any]
    priority: int = 100
    enabled: bool = True


class TenantOut(Entity):
    slug: str
    name: str
    status: str


class TenantWrite(Request):
    slug: str = Field(pattern=r"^[a-z0-9-]{2,40}$")
    name: Name
    status: Literal["active", "suspended"] = "active"


class SettingsOut(Response):
    values: dict[str, Any]


class SettingsUpdate(Request):
    values: dict[str, Any]


class QuotaOut(Response):
    monthly_token_limit: int | None
    monthly_cost_limit_usd: float | None
    storage_limit_gb: int | None
    max_users: int | None
    max_docs: int | None
    requests_per_minute: int | None


class QuotaUpdate(Request):
    monthly_token_limit: int | None = Field(None, ge=0)
    monthly_cost_limit_usd: float | None = Field(None, ge=0, allow_inf_nan=False)
    storage_limit_gb: int | None = Field(None, ge=0)
    max_users: int | None = Field(None, ge=0)
    max_docs: int | None = Field(None, ge=0)
    requests_per_minute: int | None = Field(None, ge=0)
