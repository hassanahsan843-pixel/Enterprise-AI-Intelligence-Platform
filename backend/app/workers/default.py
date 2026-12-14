"""General background worker: workflows."""

from uuid import UUID

import dramatiq
import structlog

from app.core.config import get_settings
from app.core.resources import Resources
from app.services import workflows
from app.workers import broker as _broker  # noqa: F401  (configures the broker)

log = structlog.get_logger()
_resources: Resources | None = None


@dramatiq.actor(queue_name="default", max_retries=3)
def default_ping(token: str) -> None:
    log.info("default_ping", token=token)


@dramatiq.actor(queue_name="default", max_retries=3, time_limit=300_000)
async def run_workflow(tenant_id: str, run_id: str, request_id: str | None = None) -> None:
    from app.workers.ingestion import bind

    bind(request_id, tenant_id=tenant_id, run_id=run_id)
    global _resources
    if _resources is None:
        _resources = Resources(get_settings())
    await workflows.execute(_resources, UUID(tenant_id), UUID(run_id))
