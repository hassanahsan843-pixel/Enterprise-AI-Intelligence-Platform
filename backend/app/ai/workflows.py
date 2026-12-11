"""The deterministic core of the document workflows. No I/O and no language model.

Every statement they produce is a verbatim quote with its source, so nothing can be invented.
"""

import difflib
import re
from dataclasses import dataclass

from app.ai.citations import numbers, overlap

_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


@dataclass(frozen=True)
class Passage:
    document_id: str
    title: str
    section: str
    page: int | None
    text: str

    def source(self) -> dict[str, object]:
        return {"document_id": self.document_id, "title": self.title, "page": self.page}


def sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE.split(text) if len(s.strip()) > 2]


def _sections(passages: list[Passage]) -> dict[str, tuple[Passage, list[str]]]:
    """Heading -> (first passage, sentences without the repeated overlap between chunks)."""
    found: dict[str, tuple[Passage, list[str]]] = {}
    for passage in passages:
        _, lines = found.setdefault(passage.section.casefold(), (passage, []))
        lines.extend(s for s in sentences(passage.text) if s not in lines)
    return found


def compare(old: list[Passage], new: list[Passage]) -> list[dict[str, object]]:
    """Differences between two documents, section by section."""
    left, right = _sections(old), _sections(new)
    result: list[dict[str, object]] = []

    def add(section: str, change: str, a: Passage | None, before: str,
            b: Passage | None, after: str) -> None:  # fmt: skip
        result.append(
            {
                "section": section,
                "change": change,
                "old": before,
                "new": after,
                "old_source": a.source() if a else None,
                "new_source": b.source() if b else None,
            }
        )

    for key, (a, before) in left.items():
        if key not in right:
            add(a.section, "removed", a, " ".join(before), None, "")
            continue
        b, after = right[key]
        matcher = difflib.SequenceMatcher(a=before, b=after, autojunk=False)
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                continue
            change = {"replace": "changed", "delete": "removed", "insert": "added"}[tag]
            add(a.section, change, a, " ".join(before[i1:i2]), b, " ".join(after[j1:j2]))
    for key, (b, after) in right.items():
        if key not in left:
            add(b.section, "added", None, "", b, " ".join(after))
    return result


def summarize(passages: list[Passage]) -> list[dict[str, object]]:
    """The opening sentence of each section of one document."""
    return [
        {"section": p.section, "text": lines[0], "source": p.source()}
        for p, lines in _sections(passages).values()
        if lines
    ]


def contradictions(
    documents: list[list[Passage]], similarity: float = 0.6, limit: int = 100
) -> list[dict[str, object]]:
    """Sentences from different documents that say nearly the same thing with different
    numbers. A word-overlap heuristic: it misses contradictions in wording alone."""
    claims = [
        (index, passage, sentence, numbers(sentence))
        for index, passages in enumerate(documents)
        for passage in passages
        for sentence in sentences(passage.text)
        if numbers(sentence)
    ]
    found: list[dict[str, object]] = []
    seen: set[tuple[str, str]] = set()
    for position, (i, a, first, x) in enumerate(claims):
        for j, b, second, y in claims[position + 1 :]:
            if i == j or x == y or (first, second) in seen:
                continue
            if min(overlap(first, second), overlap(second, first)) >= similarity:
                seen.add((first, second))
                found.append(
                    {
                        "first": first,
                        "first_source": a.source(),
                        "second": second,
                        "second_source": b.source(),
                    }
                )
                if len(found) >= limit:
                    return found
    return found
