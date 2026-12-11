"""Who is making this request. Built only from server-side session data."""

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class Subject:
    tenant_id: UUID
    user_id: UUID
    clearance: int
    department_id: UUID | None
    principals: frozenset[str]

    def attributes(self) -> dict[str, object]:
        return {
            "clearance": self.clearance,
            "department_id": self.department_id,
            "user_id": self.user_id,
        }


@dataclass(frozen=True)
class RequestContext(Subject):
    request_id: str
    session_id: UUID
    mfa_state: str  # ok | verify | enroll
    email: str
    display_name: str
    locale: str
    roles: frozenset[str]
    permissions: frozenset[str]
    tenant_requests_per_minute: int | None = None

    @property
    def is_platform_admin(self) -> bool:
        return "platform_admin" in self.roles
