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


def dispatch(tenant_id: UUID, event_type: str, payload: dict[str, Any]) -> None:
    # The request that caused the event, so the worker logs under its ID.
    trace = payload.get("request_id")
    tenant = str(tenant_id)
    if event_type == "ingest.stage":
        actor = ingestion.STAGE_ACTORS.get(payload["stage"], ingestion.default_stage)
        actor.send(tenant, payload["version_id"], payload["stage"], trace)
    elif event_type == "document.delete":
        ingestion.purge_document.send(tenant, payload["document_id"], trace)
    elif event_type == "workflow.run":
        default.run_workflow.send(tenant, payload["run_id"], trace)
    else:
        log.warning("unknown_event", event_type=event_type)


async def relay_once(res: Resources) -> int:
    async with res.sessions() as db, db.begin():
        rows = (await db.execute(text("SELECT * FROM claim_outbox(:n)"), {"n": BATCH})).all()
        for row in rows:
            dispatch(row.tenant_id, row.event_type, row.payload)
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
