"""The pipeline's outside services: object storage, virus scanner and embedding model."""

import asyncio
import hashlib
import math
import struct
from pathlib import Path
from typing import Protocol

import httpx

from app.core import reliability
from app.core.config import Settings
from app.core.resources import Resources
from app.ingestion.errors import PermanentError, Rejected

BATCH = 64


async def put_bytes(res: Resources, bucket: str, key: str, data: bytes) -> None:
    async with res.s3() as client:
        await client.put_object(Bucket=bucket, Key=key, Body=data)


async def get_bytes(res: Resources, bucket: str, key: str) -> bytes:
    async with res.s3() as client:
        response = await client.get_object(Bucket=bucket, Key=key)
        async with response["Body"] as body:
            data: bytes = await body.read()
    return data


async def download(res: Resources, bucket: str, key: str, target: Path) -> None:
    async with res.s3() as client:
        await client.download_file(bucket, key, str(target))


async def delete_keys(res: Resources, bucket: str, keys: list[str]) -> None:
    async with res.s3() as client:
        for key in keys:
            await client.delete_object(Bucket=bucket, Key=key)


async def scan(settings: Settings, path: Path) -> None:
    """Stream the file to ClamAV. If the scanner is unreachable the stage retries: a file
    is never accepted unscanned."""
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(settings.clamav_host, settings.clamav_port), 5
    )
    try:
        writer.write(b"zINSTREAM\0")
        with path.open("rb") as handle:
            while chunk := handle.read(64 * 1024):
                writer.write(struct.pack("!I", len(chunk)) + chunk)
                await writer.drain()
        writer.write(struct.pack("!I", 0))
        await writer.drain()
        reply = (await asyncio.wait_for(reader.read(4096), 120)).decode(errors="replace")
    finally:
        writer.close()
    if "FOUND" in reply:
        raise Rejected("malware_detected")
    if "size limit exceeded" in reply:
        raise PermanentError("too_large_to_scan")
    if not reply.rstrip("\0\n").endswith("OK"):
        raise RuntimeError("virus scanner returned an error")


class Embedder(Protocol):
    async def embed(self, texts: list[str]) -> tuple[list[list[float]], str]:
        """Return one vector per text and the model version that produced them."""
        ...


class HttpEmbedder:
    def __init__(self, settings: Settings, model: str) -> None:
        self.url, self.model = settings.model_server_url, model

    async def embed(self, texts: list[str]) -> tuple[list[list[float]], str]:
        # The first call downloads and loads the model, which takes minutes.
        async with reliability.guarded("model-server"), httpx.AsyncClient(timeout=600) as client:
            response = await client.post(
                f"{self.url}/embed",
                json={"model": self.model, "texts": texts},
                headers=reliability.trace_headers(),
            )
            response.raise_for_status()
        body = response.json()
        return body["vectors"], body["model_version"]


class FakeEmbedder:
    """Deterministic stand-in for tests. Vectors carry no meaning."""

    def __init__(self, dim: int = 1024) -> None:
        self.dim = dim

    async def embed(self, texts: list[str]) -> tuple[list[list[float]], str]:
        vectors = []
        for value in texts:
            seed = hashlib.sha256(value.encode()).digest()
            raw = [seed[i % 32] - 127.5 for i in range(self.dim)]
            norm = math.sqrt(sum(x * x for x in raw))
            vectors.append([x / norm for x in raw])
        return vectors, "fake@1"


class Tokenizer(Protocol):
    async def count(self, texts: list[str]) -> list[int]:
        """Tokens per text, as the embedding model counts them."""
        ...


class HttpTokenizer:
    def __init__(self, settings: Settings, model: str) -> None:
        self.url, self.model = settings.model_server_url, model

    async def count(self, texts: list[str]) -> list[int]:
        counts: list[int] = []
        async with reliability.guarded("model-server"), httpx.AsyncClient(timeout=600) as client:
            for start in range(0, len(texts), BATCH):
                response = await client.post(
                    f"{self.url}/tokenize",
                    json={"model": self.model, "texts": texts[start : start + BATCH]},
                    headers=reliability.trace_headers(),
                )
                response.raise_for_status()
                counts.extend(int(n) for n in response.json()["counts"])
        if len(counts) != len(texts):
            raise PermanentError("invalid_token_counts")
        return counts


class EstimatingTokenizer:
    """The chunker's own estimate, for tests and the fake embedding provider."""

    async def count(self, texts: list[str]) -> list[int]:
        from app.ingestion.chunking import count_tokens

        return [count_tokens(t) for t in texts]


def tokenizer_for(settings: Settings, model: str) -> Tokenizer:
    if settings.embedding_provider == "fake":
        return EstimatingTokenizer()
    return HttpTokenizer(settings, model)


def embedder_for(settings: Settings, model: str) -> Embedder:
    if settings.embedding_provider == "fake":
        return FakeEmbedder()
    return HttpEmbedder(settings, model)


async def embed_all(
    embedder: Embedder, texts: list[str], dim: int
) -> tuple[list[list[float]], str]:
    vectors: list[list[float]] = []
    version = ""
    for start in range(0, len(texts), BATCH):
        batch, version = await embedder.embed(texts[start : start + BATCH])
        vectors.extend(batch)
    if len(vectors) != len(texts) or any(
        len(v) != dim or not all(map(math.isfinite, v)) for v in vectors
    ):
        raise PermanentError("invalid_embeddings")
    return vectors, version
