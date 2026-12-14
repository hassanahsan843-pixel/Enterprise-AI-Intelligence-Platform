"""Fusing, de-duplicating and selecting results. No I/O."""

import math
import re
import uuid
from collections.abc import Sequence

from app.ai.retrieval.types import Candidate, Config

Hits = Sequence[tuple[uuid.UUID, float]]
NEAR_DUPLICATE = 0.97


def rrf(rankings: Sequence[Hits], k: int = 60) -> dict[uuid.UUID, float]:
    """Reciprocal rank fusion: only the positions count, so the score scales need not match."""
    scores: dict[uuid.UUID, float] = {}
    for ranking in rankings:
        for rank, (identifier, _) in enumerate(ranking, start=1):
            scores[identifier] = scores.get(identifier, 0.0) + 1 / (k + rank)
    return scores


def _scaled(hits: Hits) -> dict[uuid.UUID, float]:
    if not hits:
        return {}
    low, high = min(s for _, s in hits), max(s for _, s in hits)
    return {i: (s - low) / (high - low) if high > low else 1.0 for i, s in hits}


def weighted(dense: Hits, sparse: Hits, alpha: float) -> dict[uuid.UUID, float]:
    a, b = _scaled(dense), _scaled(sparse)
    return {i: alpha * a.get(i, 0.0) + (1 - alpha) * b.get(i, 0.0) for i in a.keys() | b.keys()}


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b):
        raise ValueError("vectors differ in length")
    norm = math.sqrt(math.sumprod(a, a) * math.sumprod(b, b))
    return math.sumprod(a, b) / norm if norm else 0.0


class _Similarity:
    """Cosine between candidates, with each vector's length worked out once. math.sumprod
    runs in C: comparing 1024-dimension vectors in a Python loop cost hundreds of
    milliseconds a search, all of it on the event loop."""

    def __init__(self) -> None:
        self.norms: dict[uuid.UUID, float] = {}

    def norm(self, item: Candidate) -> float:
        found = self.norms.get(item.chunk_id)
        if found is None:
            found = self.norms[item.chunk_id] = math.sqrt(
                math.sumprod(item.embedding, item.embedding)
            )
        return found

    def __call__(self, a: Candidate, b: Candidate) -> float:
        if len(a.embedding) != len(b.embedding):
            raise ValueError("vectors differ in length")
        norm = self.norm(a) * self.norm(b)
        return math.sumprod(a.embedding, b.embedding) / norm if norm else 0.0


def _numbers(value: str) -> list[str]:
    return re.findall(r"\d+", value)


def deduplicate(ordered: Sequence[Candidate]) -> list[Candidate]:
    """Drop repeats, keeping the best ranked. Passages that differ in any number are kept
    however similar they look: "25 days" and "30 days" are different answers."""
    similar = _Similarity()
    kept: list[Candidate] = []
    for item in ordered:
        if not any(
            item.content_hash == other.content_hash
            or (
                similar(item, other) > NEAR_DUPLICATE
                and _numbers(item.content) == _numbers(other.content)
            )
            for other in kept
        ):
            kept.append(item)
    return kept


def select(ordered: Sequence[Candidate], config: Config, single_document: bool) -> list[Candidate]:
    """Pick up to final_k within the token budget, trading relevance against variety (MMR)
    and limiting how much one document may contribute."""
    if not ordered:
        return []
    top, low = max(c.score for c in ordered), min(c.score for c in ordered)
    relevance = {c.chunk_id: (c.score - low) / (top - low) if top > low else 1.0 for c in ordered}
    per_document: dict[uuid.UUID, int] = {}
    chosen: list[Candidate] = []
    remaining, spent = list(ordered), 0

    # Each candidate's highest similarity to anything chosen so far, updated as choices are
    # made, so every candidate is compared with each choice once.
    similar = _Similarity()
    overlap: dict[uuid.UUID, float] = {c.chunk_id: 0.0 for c in ordered}

    def value(item: Candidate) -> float:
        return (
            config.mmr_lambda * relevance[item.chunk_id]
            - (1 - config.mmr_lambda) * overlap[item.chunk_id]
        )

    while remaining and len(chosen) < config.final_k:
        best = max(remaining, key=value)
        remaining.remove(best)
        used = per_document.get(best.document_id, 0)
        if not single_document and used >= config.max_per_document:
            continue
        if spent + best.token_count > config.token_budget:
            continue
        chosen.append(best)
        spent += best.token_count
        per_document[best.document_id] = used + 1
        for item in remaining:
            overlap[item.chunk_id] = max(overlap[item.chunk_id], similar(item, best))
    # Present the strongest evidence first.
    return sorted(chosen, key=lambda c: c.score, reverse=True)
