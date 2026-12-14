"""Lazy model loading. Heavy libraries are imported only when a model is first used."""

import threading
from pathlib import Path
from typing import Any, Protocol

# Only these models may be requested. Callers must not be able to make the server
# download an arbitrary repository from the model hub.
EMBEDDING_MODELS = {"BAAI/bge-m3"}
RERANK_MODELS = {"BAAI/bge-reranker-v2-m3"}


class Backend(Protocol):
    def embed(self, model: str, texts: list[str]) -> tuple[list[list[float]], str]: ...

    def rerank(self, model: str, query: str, passages: list[str]) -> list[float]: ...

    def count_tokens(self, model: str, texts: list[str]) -> list[int]: ...


def cached_revision(model: str, hub_cache: Path) -> str:
    """Commit hash of the downloaded model, as recorded by the Hugging Face cache."""
    ref = hub_cache / f"models--{model.replace('/', '--')}" / "refs" / "main"
    return ref.read_text().strip() if ref.is_file() else "unknown"


class SentenceTransformerBackend:
    def __init__(self) -> None:
        self._models: dict[str, Any] = {}
        self._lock = threading.Lock()

    def _load(self, name: str, cross_encoder: bool) -> Any:
        with self._lock:
            if name not in self._models:
                from sentence_transformers import CrossEncoder, SentenceTransformer

                loader = CrossEncoder if cross_encoder else SentenceTransformer
                self._models[name] = loader(name)
            return self._models[name]

    def embed(self, model: str, texts: list[str]) -> tuple[list[list[float]], str]:
        encoder = self._load(model, cross_encoder=False)
        vectors = encoder.encode(texts, batch_size=16, normalize_embeddings=True)
        from huggingface_hub.constants import HF_HUB_CACHE

        revision = cached_revision(model, Path(HF_HUB_CACHE))
        return vectors.tolist(), f"{model}@{revision[:12]}"

    def rerank(self, model: str, query: str, passages: list[str]) -> list[float]:
        scorer = self._load(model, cross_encoder=True)
        scores = scorer.predict([(query, p) for p in passages], batch_size=16)
        return [float(s) for s in scores]

    def count_tokens(self, model: str, texts: list[str]) -> list[int]:
        tokenizer = self._load(model, cross_encoder=False).tokenizer
        encoded = tokenizer(texts, add_special_tokens=True, truncation=False)["input_ids"]
        return [len(ids) for ids in encoded]
