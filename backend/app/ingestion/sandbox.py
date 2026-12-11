"""Run a parser in a child process with limited CPU time and memory and no secrets."""

import asyncio
import json
import os
import sys
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

from app.ingestion.errors import PermanentError, Rejected

REJECT_CODES = {"encrypted_document", "corrupt_file"}


def _limit(cpu_seconds: int, memory_mb: int) -> Callable[[], None] | None:
    if sys.platform == "win32":  # workers run on Linux; this keeps host tooling importable
        return None

    def apply() -> None:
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
