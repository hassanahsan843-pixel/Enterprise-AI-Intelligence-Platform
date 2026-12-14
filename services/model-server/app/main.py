"""Internal inference service for embeddings and reranking. Not exposed to end users."""

from typing import Annotated

from fastapi import FastAPI, HTTPException, Response
from prometheus_client import CONTENT_TYPE_LATEST, Histogram, generate_latest
from pydantic import BaseModel, ConfigDict, Field

from app.models import EMBEDDING_MODELS, RERANK_MODELS, Backend, SentenceTransformerBackend

LATENCY = Histogram("model_inference_seconds", "Inference duration", ["operation", "model"])

Text = Annotated[str, Field(min_length=1, max_length=32_000)]


class EmbedRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str = "BAAI/bge-m3"
    texts: list[Text] = Field(min_length=1, max_length=64)


class EmbedResponse(BaseModel):
    model_config = ConfigDict(protected_namespaces=())
    vectors: list[list[float]]
    dim: int
    model_version: str


class TokenizeResponse(BaseModel):
    counts: list[int]


class RerankRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str = "BAAI/bge-reranker-v2-m3"
    query: Text
    passages: list[Text] = Field(min_length=1, max_length=100)


class RerankResponse(BaseModel):
    scores: list[float]


def create_app(backend: Backend | None = None) -> FastAPI:
    app = FastAPI(title="EAP model server", version="0.1.0")
    models = backend or SentenceTransformerBackend()

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/metrics", include_in_schema=False)
    def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    # Plain "def" endpoints run in a thread pool, so inference never blocks the event loop.
    @app.post("/embed")
    def embed(request: EmbedRequest) -> EmbedResponse:
        if request.model not in EMBEDDING_MODELS:
            raise HTTPException(400, "Unknown embedding model")
        with LATENCY.labels("embed", request.model).time():
            vectors, version = models.embed(request.model, request.texts)
        return EmbedResponse(vectors=vectors, dim=len(vectors[0]), model_version=version)

    @app.post("/tokenize")
    def tokenize(request: EmbedRequest) -> TokenizeResponse:
        """Token counts from the embedding model's own tokenizer, special tokens included."""
        if request.model not in EMBEDDING_MODELS:
            raise HTTPException(400, "Unknown embedding model")
        with LATENCY.labels("tokenize", request.model).time():
            counts = models.count_tokens(request.model, request.texts)
        return TokenizeResponse(counts=counts)

    @app.post("/rerank")
    def rerank(request: RerankRequest) -> RerankResponse:
        if request.model not in RERANK_MODELS:
            raise HTTPException(400, "Unknown rerank model")
        with LATENCY.labels("rerank", request.model).time():
            scores = models.rerank(request.model, request.query, request.passages)
        return RerankResponse(scores=scores)

    return app


app = create_app()
