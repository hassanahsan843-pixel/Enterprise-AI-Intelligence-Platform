"""Publish committed outbox events to RabbitMQ. At-least-once; consumers are idempotent."""

import asyncio
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import text

from app.core.config import get_settings
from app.core.resources import Resources
from app.workers import default, ingestion

log = structlog.get_logger()
BATCH = 100
IDLE_SECONDS = 0.5


class Malformed(ValueError):
    """An event that can never be delivered, however often it is retried."""


def _field(payload: dict[str, Any], name: str) -> str:
    value = payload.get(name) if isinstance(payload, dict) else None
    if not isinstance(value, str) or not value:
        raise Malformed(f"missing {name}")
    return value


def dispatch(tenant_id: UUID, event_type: str, payload: dict[str, Any]) -> None:
    # The request that caused the event, so the worker logs under its ID.
    trace = payload.get("request_id") if isinstance(payload, dict) else None
    tenant = str(tenant_id)
    if event_type == "ingest.stage":
        stage = _field(payload, "stage")
        actor = ingestion.STAGE_ACTORS.get(stage, ingestion.default_stage)
        actor.send(tenant, _field(payload, "version_id"), stage, trace)
    elif event_type == "document.delete":
        ingestion.purge_document.send(tenant, _field(payload, "document_id"), trace)
    elif event_type == "workflow.run":
        default.run_workflow.send(tenant, _field(payload, "run_id"), trace)
    else:
        log.warning("unknown_event", event_type=event_type)


async def relay_once(res: Resources) -> int:
    """Publish one batch. A broker error rolls the batch back to be retried; an event that is
    malformed is logged and set aside, so it cannot hold up every event behind it."""
    async with res.sessions() as db, db.begin():
        rows = (await db.execute(text("SELECT * FROM claim_outbox(:n)"), {"n": BATCH})).all()
        for row in rows:
            try:
                dispatch(row.tenant_id, row.event_type, row.payload)
            except Malformed as exc:
                log.error(
                    "outbox_event_dropped",
                    event_id=str(row.id),
                    event_type=row.event_type,
                    reason=str(exc),
                )
        if rows:
            await db.execute(
                text("SELECT mark_outbox_published(:ids)"), {"ids": [r.id for r in rows]}
            )
    return len(rows)


async def main() -> None:
    res = Resources(get_settings())
    log.info("relay_started")
    while True:
        try:
            published = await relay_once(res)
        except Exception:
            log.exception("relay_error")
            await asyncio.sleep(5)
            continue
        if not published:
            await asyncio.sleep(IDLE_SECONDS)


if __name__ == "__main__":
    asyncio.run(main())
