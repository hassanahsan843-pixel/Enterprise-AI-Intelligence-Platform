"""Audit trail. Rows are written in the same transaction as the change they describe, so
there is no change without its record. Metadata must never contain document or prompt text.
"""

import ipaddress
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import structlog
from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.platform import AuditLog

log = structlog.get_logger()


@dataclass(frozen=True)
class Client:
    ip: str | None
    user_agent: str | None
    request_id: str | None


def truncate_ip(value: str) -> str | None:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return None
    prefix = 24 if address.version == 4 else 48
    return str(ipaddress.ip_network(f"{value}/{prefix}", strict=False).network_address)


def client_of(request: Request) -> Client:
    host = request.client.host if request.client else ""
    agent = request.headers.get("user-agent")
    return Client(
        ip=truncate_ip(host),
        user_agent=agent[:300] if agent else None,
        request_id=getattr(request.state, "request_id", None),
    )


def record(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    client: Client,
    action: str,
    resource_type: str,
    actor_user_id: UUID | None = None,
    resource_id: object = None,
    outcome: str = "allowed",
    actor_type: str = "user",
    meta: dict[str, Any] | None = None,
) -> None:
    db.add(
        AuditLog(
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            actor_type=actor_type,
            action=action,
            resource_type=resource_type,
            resource_id=None if resource_id is None else str(resource_id),
            outcome=outcome,
            ip=client.ip,
            user_agent=client.user_agent,
            request_id=client.request_id,
            meta=meta or {},
        )
    )
    log.info("audit", action=action, resource_type=resource_type, outcome=outcome)
