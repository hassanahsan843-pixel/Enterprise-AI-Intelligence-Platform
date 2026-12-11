"""Ingestion workers. Heavy stages have their own queues so they can be scaled apart."""

from typing import Any
from uuid import UUID

import dramatiq
import structlog

from app.core.config import get_settings
from app.core.resources import Resources
from app.ingestion import pipeline
from app.workers import broker as _broker  # noqa: F401  (configures the broker)

log = structlog.get_logger()
_resources: Resources | None = None

# The runner records failures and stops retrying after pipeline.MAX_ATTEMPTS.
RETRY: dict[str, Any] = {
    "max_retries": pipeline.MAX_ATTEMPTS,
    "min_backoff": 10_000,
    "max_backoff": 600_000,
    "time_limit": 1_200_000,
}


def _shared() -> Resources:
    global _resources
    if _resources is None:
        _resources = Resources(get_settings())
    return _resources


async def _run(tenant_id: str, version_id: str, stage: str) -> None:
    structlog.contextvars.bind_contextvars(tenant_id=tenant_id, version_id=version_id)
    await pipeline.run_stage(_shared(), UUID(tenant_id), UUID(version_id), stage)


@dramatiq.actor(queue_name="ingest.default", **RETRY)
async def default_stage(tenant_id: str, version_id: str, stage: str) -> None:
    await _run(tenant_id, version_id, stage)


@dramatiq.actor(queue_name="ingest.extract", **RETRY)
async def extract_stage(tenant_id: str, version_id: str, stage: str) -> None:
    await _run(tenant_id, version_id, stage)


@dramatiq.actor(queue_name="ingest.embed", **RETRY)
async def embed_stage(tenant_id: str, version_id: str, stage: str) -> None:
    await _run(tenant_id, version_id, stage)


@dramatiq.actor(queue_name="ingest.default", max_retries=20, min_backoff=10_000)
async def purge_document(tenant_id: str, document_id: str) -> None:
    await pipeline.purge_document(_shared(), UUID(tenant_id), UUID(document_id))


@dramatiq.actor(queue_name="ingest.default", max_retries=5)
def ingestion_ping(token: str) -> None:
    log.info("ingestion_ping", token=token)


STAGE_ACTORS = {"extract": extract_stage, "embed": embed_stage}
