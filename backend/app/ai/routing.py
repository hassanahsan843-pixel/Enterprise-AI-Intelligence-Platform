"""Model routing: send easy questions to a fast model and hard ones to a strong one.

A chat model opts in with `params.tier` = "fast" or "strong" in the model registry. Models
without a tier are "general" and serve every question. Routing only reorders the usable
models: anything that fails still falls through to the next, so routing can never leave a
question unanswered that the plain order would have answered.

How hard a question is comes from cheap signals known before generation: its length, words
that ask for comparison, reasoning or several parts, numbers to work with, and how many
documents the selected sources come from. No model call is spent on deciding.
"""

import re
from collections.abc import Sequence
from typing import Any, Literal

Tier = Literal["fast", "strong"]

_REASONING = re.compile(
    r"\b(compare|comparison|differ|difference|versus|vs|contrast|why|explain|analy[sz]e|"
    r"trade-?offs?|pros|cons|evaluate|implications?|recommend|calculate|total|sum|"
    r"step[- ]by[- ]step|summari[sz]e|both|each|all of)\b",
    re.IGNORECASE,
)
STRONG_AT = 3  # points at which a question counts as hard


def difficulty(question: str, documents: int) -> int:
    """Points for what makes a question hard to answer well (0 = a lookup)."""
    words = len(question.split())
    points = (words > 25) + (words > 50)
    points += min(2, len(_REASONING.findall(question)))
    points += question.count("?") > 1  # several questions in one
    points += len(re.findall(r"\d+(?:[.,]\d+)?", question)) >= 2  # numbers to work with
    points += documents >= 3  # an answer drawn from several documents
    return points


def tier_for(question: str, documents: int) -> Tier:
    return "strong" if difficulty(question, documents) >= STRONG_AT else "fast"


def _tier(model: Any) -> str:
    params = getattr(model, "params", None) or {}
    value = params.get("tier") if isinstance(params, dict) else None
    return value if value in ("fast", "strong") else "general"


def route[T](usable: Sequence[tuple[T, str]], wanted: Tier) -> list[tuple[T, str]]:
    """The usable models, the wanted tier first, then general models, then the other tier;
    the existing order (tenant default first) is kept within each group."""
    rank = {wanted: 0, "general": 1}
    return sorted(usable, key=lambda pair: rank.get(_tier(pair[0]), 2))
