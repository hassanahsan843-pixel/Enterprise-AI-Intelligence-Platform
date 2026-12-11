"""Ranking metrics. `retrieved` is best first; `relevant` is the set of right answers."""

import math
from collections.abc import Hashable, Sequence
from collections.abc import Set as AbstractSet


def recall_at(retrieved: Sequence[Hashable], relevant: AbstractSet[Hashable], k: int) -> float:
    return len(set(retrieved[:k]) & relevant) / len(relevant)


def precision_at(retrieved: Sequence[Hashable], relevant: AbstractSet[Hashable], k: int) -> float:
    return len(set(retrieved[:k]) & relevant) / k


def reciprocal_rank(retrieved: Sequence[Hashable], relevant: AbstractSet[Hashable]) -> float:
    return next((1 / n for n, item in enumerate(retrieved, 1) if item in relevant), 0.0)


def ndcg_at(retrieved: Sequence[Hashable], relevant: AbstractSet[Hashable], k: int) -> float:
    """Binary relevance. A repeated item counts only the first time."""
    seen: set[Hashable] = set()
    gain = 0.0
    for rank, item in enumerate(retrieved[:k], 1):
        if item in relevant and item not in seen:
            gain += 1 / math.log2(rank + 1)
        seen.add(item)
    ideal = sum(1 / math.log2(rank + 1) for rank in range(1, min(len(relevant), k) + 1))
    return gain / ideal
