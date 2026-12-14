"""The parser service: document parsing in its own container, cut off from everything else.

Parsers read hostile files, so the ingestion worker does not run them itself. It sends the
file here and gets the extracted text back. This container sits on a network that only the
worker can reach and that has no route out: a compromised parser cannot reach the database,
object storage, the queue, the model server or the internet. It holds no credentials, runs as
an unprivileged user on a read-only filesystem with every capability dropped, and still runs
each parse in a child process with CPU, memory and time limits (sandbox.py).

Configuration comes from plain, non-secret variables:
PARSER_LANGUAGES (tesseract languages), PARSER_TIMEOUT_SECONDS, PARSER_MEMORY_MB,
PARSER_MAX_BYTES.
"""

import os
import re
import tempfile
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from app.ingestion import formats
from app.ingestion.errors import PermanentError, Rejected
from app.ingestion.sandbox import run_parser

LANGUAGES = os.environ.get("PARSER_LANGUAGES", "eng")
TIMEOUT = int(os.environ.get("PARSER_TIMEOUT_SECONDS", "120"))
MEMORY = int(os.environ.get("PARSER_MEMORY_MB", "1536"))
MAX_BYTES = int(os.environ.get("PARSER_MAX_BYTES", str(100 * 1024 * 1024)))
_LANGUAGES = re.compile(r"^[a-z_]{3,8}(\+[a-z_]{3,8})*$")


async def parse(request: Request) -> JSONResponse:
    kind = request.query_params.get("kind", "")
    if kind not in formats.MIME_TYPES:
        return JSONResponse({"error": "unknown_kind"}, status_code=400)
    languages = request.query_params.get("languages") or LANGUAGES
    if not _LANGUAGES.match(languages):
        return JSONResponse({"error": "bad_languages"}, status_code=400)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / f"original.{kind}"
        size = 0
        with path.open("wb") as handle:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_BYTES:
                    return JSONResponse({"error": "too_large"}, status_code=413)
                handle.write(chunk)
        try:
            result = await run_parser(kind, path, languages, TIMEOUT, MEMORY)
        except Rejected as exc:
            return JSONResponse({"error": exc.code, "rejected": True}, status_code=422)
        except PermanentError as exc:
            return JSONResponse({"error": exc.code, "rejected": False}, status_code=422)
    return JSONResponse(result)


async def health(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


app = Starlette(routes=[Route("/parse", parse, methods=["POST"]), Route("/healthz", health)])
