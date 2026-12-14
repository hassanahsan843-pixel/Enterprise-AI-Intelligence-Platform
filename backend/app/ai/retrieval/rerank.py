"""Second-pass scoring of the best candidates with a cross-encoder."""

import math
from collections.abc import Sequence
from typing import Protocol

import httpx

from app.core import reliability
from app.core.config import Settings


class Reranker(Protocol):
    async def scores(self, query: str, passages: Sequence[str]) -> list[float]:
        """One relevance score between 0 and 1 per passage."""
        ...


class HttpReranker:
    def __init__(self, settings: Settings) -> None:
        self.url, self.timeout = settings.model_server_url, settings.rerank_timeout_seconds

    async def scores(self, query: str, passages: Sequence[str]) -> list[float]:
        async with (
            reliability.guarded("model-server"),
            httpx.AsyncClient(timeout=self.timeout) as client,
        ):
            response = await client.post(
                f"{self.url}/rerank",
                json={"query": query, "passages": [p[:32_000] for p in passages]},
                headers=reliability.trace_headers(),
            )
            response.raise_for_status()
        result = [float(s) for s in response.json()["scores"]]
        if len(result) != len(passages) or not all(map(math.isfinite, result)):
            raise ValueError("reranker returned invalid scores")
        return result


def reranker_for(settings: Settings) -> Reranker | None:
    return HttpReranker(settings) if settings.reranker == "http" else None
