"""Run a parser in a child process with limited CPU time and memory and no secrets, or send
the file to the isolated parser service (parser_service.py) when one is configured."""

import asyncio
import json
import os
import sys
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

import httpx

from app.ingestion.errors import PermanentError, Rejected

REJECT_CODES = {"encrypted_document", "corrupt_file"}


def _limit(cpu_seconds: int, memory_mb: int) -> Callable[[], None] | None:
    if sys.platform == "win32":  # pragma: no cover - workers run on Linux; keeps host tools working
        return None

    def apply() -> None:  # pragma: no cover - runs in the child, which coverage does not trace
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
        limit = memory_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))

    return apply


async def run_parser(
    kind: str, path: Path, languages: str, limit_seconds: int, memory_mb: int
) -> dict[str, Any]:
    # The child gets none of the worker's environment, which holds credentials.
    environment = {
        k: os.environ[k] for k in ("PATH", "PYTHONPATH", "SYSTEMROOT") if k in os.environ
    }
    environment |= {"OMP_THREAD_LIMIT": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "app.ingestion.parsers",
        kind,
        str(path),
        languages,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env=environment,
        cwd=Path(__file__).resolve().parents[2],
        preexec_fn=_limit(limit_seconds, memory_mb),
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), limit_seconds)
    except TimeoutError as exc:
        with suppress(ProcessLookupError):  # it may have just exited
            process.kill()
        await process.wait()
        raise PermanentError("parser_timeout") from exc
    if process.returncode != 0:
        raise PermanentError("resource_limit")
    result: dict[str, Any] = json.loads(output)
    if code := result.get("error"):
        raise (Rejected if code in REJECT_CODES else PermanentError)(code)
    return result


async def run_remote(
    url: str, kind: str, path: Path, languages: str, limit_seconds: int
) -> dict[str, Any]:
    """Parse in the parser service. Connection problems raise a plain error so the stage is
    retried; a file the parser refuses raises the same errors as a local parse."""
    from app.core import reliability  # not needed, nor installed, inside the parser image

    async def body() -> Any:
        with path.open("rb") as handle:
            while chunk := handle.read(1 << 20):
                yield chunk

    async with (
        reliability.guarded("parser"),
        httpx.AsyncClient(timeout=limit_seconds + 30) as client,
    ):
        response = await client.post(
            f"{url.rstrip('/')}/parse",
            params={"kind": kind, "languages": languages},
            content=body(),
            headers={"content-type": "application/octet-stream", **reliability.trace_headers()},
        )
        if response.status_code >= 500:
            response.raise_for_status()
    if response.status_code == 422:
        problem = response.json()
        raise (Rejected if problem.get("rejected") else PermanentError)(problem["error"])
    if response.status_code == 413:
        raise Rejected("too_large")
    response.raise_for_status()
    result: dict[str, Any] = response.json()
    return result
