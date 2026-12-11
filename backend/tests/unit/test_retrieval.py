import math
import uuid
from typing import Any

import pytest

from app.ai import query as queries
from app.ai.retrieval import ranking
from app.ai.retrieval.types import Candidate, Config
from app.evaluation import retrieval as metrics

A, B, C, D = (uuid.UUID(int=n) for n in range(1, 5))


def candidate(
    n: int, content: str = "", vector: tuple[float, ...] = (), **fields: Any
) -> Candidate:
    base: dict[str, Any] = {
        "chunk_id": uuid.UUID(int=n),
        "document_id": uuid.UUID(int=100 + n),
        "version_id": uuid.UUID(int=200 + n),
        "ordinal": 0,
        "content": content or f"passage {n}",
        "content_hash": content or str(n),
        "token_count": 100,
        "section": [],
        "page_start": 1,
        "page_end": 1,
        "title": "t",
        "version_no": 1,
        "embedding": list(vector or [1.0 if i == n else 0.0 for i in range(12)]),
        "fused_score": 1 / n,
    }
    return Candidate(**base | fields)


def test_query_cleanup() -> None:
    assert queries.normalize("  What is\n\tPTO ") == "What is PTO"
    assert queries.identifiers("see POL-2026-14 and INV-7, not 2026") == ["POL-2026-14", "INV-7"]
    assert queries.expand("PTO rules", {"pto": "paid time off"}) == "PTO rules paid time off"
    assert queries.expand("laptops", {"pto": "paid time off"}) == "laptops"
    assert queries.keywords("What is the notice period? the NOTICE") == ["notice", "period"]


def test_rank_fusion() -> None:
    fused = ranking.rrf([[(A, 0.9), (B, 0.8)], [(B, 12.0), (C, 3.0)]], k=60)
    assert fused[A] == pytest.approx(1 / 61)
    assert fused[B] == pytest.approx(1 / 62 + 1 / 61)
    assert max(fused, key=fused.__getitem__) == B
    mixed = ranking.weighted([(A, 0.9), (B, 0.5)], [(B, 10.0)], alpha=0.7)
    assert mixed == {A: pytest.approx(0.7), B: pytest.approx(0.3)}


def test_duplicates_are_dropped_but_different_numbers_are_kept() -> None:
    same = (1.0, 0.0)
    first = candidate(1, "Leave is 25 days.", same)
    reworded = candidate(2, "Leave: 25 days", same)
    changed = candidate(3, "Leave is 30 days.", same)
    exact = candidate(4, "Leave is 25 days.", (0.0, 1.0))
    assert ranking.deduplicate([first, reworded, changed, exact]) == [first, changed]


def test_selection_respects_limits() -> None:
    document = uuid.UUID(int=999)
    same_doc = [candidate(n, document_id=document) for n in range(1, 6)]
    config = Config(final_k=5, max_per_document=2, token_budget=1000)
    assert len(ranking.select(same_doc, config, single_document=False)) == 2
    assert len(ranking.select(same_doc, config, single_document=True)) == 5
    tight = Config(final_k=5, token_budget=250)
    assert len(ranking.select(same_doc, tight, single_document=True)) == 2
    assert ranking.select([], config, single_document=False) == []


def test_selection_prefers_variety() -> None:
    first = candidate(1, vector=(1, 0, 0), fused_score=1.0)
    twin = candidate(2, vector=(1, 0, 0), fused_score=0.9)
    other = candidate(3, vector=(0, 1, 0), fused_score=0.8)
    last = candidate(4, vector=(0, 0, 1), fused_score=0.1)
    picked = ranking.select([first, twin, other, last], Config(final_k=2), single_document=False)
    assert picked == [first, other]


def test_metrics_on_a_worked_example() -> None:
    retrieved, relevant = [A, B, C, D], {B, D}
    assert metrics.recall_at(retrieved, relevant, 2) == 0.5
    assert metrics.precision_at(retrieved, relevant, 4) == 0.5
    assert metrics.reciprocal_rank(retrieved, relevant) == 0.5
    expected = (1 / math.log2(3) + 1 / math.log2(5)) / (1 + 1 / math.log2(3))
    assert metrics.ndcg_at(retrieved, relevant, 4) == pytest.approx(expected)
    assert metrics.ndcg_at([B, B], relevant, 2) < 1
    assert metrics.reciprocal_rank([A], relevant) == 0
