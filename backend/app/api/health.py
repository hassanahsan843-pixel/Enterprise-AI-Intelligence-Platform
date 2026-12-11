import asyncio
from collections.abc import Awaitable, Callable

import structlog
from fastapi import APIRouter, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

router = APIRouter(tags=["health"])
log = structlog.get_logger()


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: the process is up. Deliberately checks no dependencies."""
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(request: Request, response: Response) -> dict[str, object]:
    """Readiness: every dependency needed to serve traffic is reachable."""
    resources = request.app.state.resources
    checks: dict[str, Callable[[], Awaitable[None]]] = {
        "postgres": resources.check_postgres,
        "redis": resources.check_redis,
        "rabbitmq": resources.check_rabbitmq,
        "storage": resources.check_storage,
    }
    timeout = resources.settings.readiness_timeout_seconds

    async def run(name: str, check: Callable[[], Awaitable[None]]) -> tuple[str, str]:
        try:
            async with asyncio.timeout(timeout):
                await check()
            return name, "ok"
        except Exception as exc:
            # The error type goes to logs only; callers just learn which check failed.
            log.warning("readiness_failed", dependency=name, error=type(exc).__name__)
            return name, "error"

    results = dict(await asyncio.gather(*(run(n, c) for n, c in checks.items())))
    ready = all(v == "ok" for v in results.values())
    if not ready:
        response.status_code = 503
    return {"status": "ok" if ready else "unavailable", "checks": results}


@router.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
