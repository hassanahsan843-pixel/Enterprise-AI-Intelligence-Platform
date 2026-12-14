"""Values passed between retrieval stages."""

import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Literal


@dataclass(frozen=True)
class Filters:
    """Narrowing chosen by the caller. It can only remove results, never add them."""

    department_ids: tuple[uuid.UUID, ...] = ()
    document_types: tuple[str, ...] = ()
    document_ids: tuple[uuid.UUID, ...] = ()
    date_from: date | None = None
    date_to: date | None = None


@dataclass(frozen=True)
class Config:
    strategy: Literal["hybrid", "vector", "keyword"] = "hybrid"
    fusion: Literal["rrf", "weighted"] = "weighted"
    alpha: float = 0.8  # weight of the vector score in weighted fusion
    k_vector: int = 50
    k_keyword: int = 50
    rrf_k: int = 60
    rerank: bool = True
    rerank_top_n: int = 30
    final_k: int = 8
    max_per_document: int = 3
    token_budget: int = 6000
    mmr_lambda: float = 0.7
    ef_search: int = 100


@dataclass
class Candidate:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    version_id: uuid.UUID
    ordinal: int
    content: str
    content_hash: str
    token_count: int
    section: list[str]
    page_start: int | None
    page_end: int | None
    title: str
    version_no: int
    embedding: list[float]
    vector_rank: int | None = None
    vector_score: float | None = None
    keyword_rank: int | None = None
    keyword_score: float | None = None
    fused_score: float = 0.0
    rerank_score: float | None = None
    exact: bool = False  # contains a document code the user typed

    @property
    def score(self) -> float:
        base = self.fused_score if self.rerank_score is None else self.rerank_score
        return base + 1 if self.exact else base


@dataclass
class Source:
    """A selected chunk with the label an answer cites and where it came from."""

    label: str
    candidate: Candidate
    content: str  # the chunk, possibly with its neighbours
    token_count: int


@dataclass
class Result:
    query: str
    candidates: list[Candidate]
    selected: list[Source]
    sufficient_evidence: bool
    rerank_degraded: bool = False
    timings_ms: dict[str, float] = field(default_factory=dict)
    # The embedding service did not answer in time: keyword search alone was used.
    vector_degraded: bool = False
