"""Splitting cleaned blocks into chunks. No I/O.

Token counts are estimated from words and punctuation, long words counting extra. The
estimate runs high for English, so chunks stay well inside the embedding model's limit.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol

Block = dict[str, Any]
_PIECE = re.compile(r"\w+|[^\w\s]")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n")


def count_tokens(text: str) -> int:
    return sum((len(piece) + 7) // 8 for piece in _PIECE.findall(text))


@dataclass(frozen=True)
class ChunkConfig:
    max_tokens: int = 400
    overlap: int = 50


@dataclass
class Draft:
    content: str
    page_start: int
    page_end: int
    section_path: list[str] = field(default_factory=list)
    heading: str | None = None
    chunk_type: str = "text"

    @property
    def token_count(self) -> int:
        return count_tokens(self.content)


class Chunker(Protocol):
    version: str

    def chunk(self, blocks: list[Block], config: ChunkConfig) -> list[Draft]: ...


# A unit is an indivisible piece of text with its page: (text, page, tokens).
Unit = tuple[str, int, int]


def _units(text: str, page: int, limit: int) -> Iterable[Unit]:
    """Sentences; sentences over the limit become words; words over the limit are cut."""
    for sentence in filter(str.strip, _SENTENCE_END.split(text)):
        if (size := count_tokens(sentence)) <= limit:
            yield sentence.strip(), page, size
            continue
        for word in sentence.split():
            width = limit * 4  # a slice of this many characters can never exceed the limit
            if count_tokens(word) <= limit:
                yield word, page, count_tokens(word)
            else:
                for start in range(0, len(word), width):
                    part = word[start : start + width]
                    yield part, page, count_tokens(part)


def _pack(units: list[Unit], config: ChunkConfig) -> Iterable[list[Unit]]:
    """Greedy windows of at most max_tokens, each repeating the tail of the previous one."""
    window: list[Unit] = []
    size = 0
    fresh = 0
    for unit in units:
        if window and size + unit[2] > config.max_tokens:
            yield window
            tail: list[Unit] = []
            kept = 0
            for previous in reversed(window):
                if kept + previous[2] > config.overlap:
                    break
                tail.insert(0, previous)
                kept += previous[2]
            if kept + unit[2] > config.max_tokens:
                tail, kept = [], 0
            window, size, fresh = tail, kept, 0
        window.append(unit)
        size += unit[2]
        fresh += 1
    if fresh:
        yield window


def _draft(units: list[Unit], path: list[str]) -> Draft:
    return Draft(
        content=" ".join(u[0] for u in units),
        page_start=min(u[1] for u in units),
        page_end=max(u[1] for u in units),
        section_path=list(path),
        heading=path[-1] if path else None,
    )


def _table_drafts(item: Block, path: list[str], config: ChunkConfig) -> Iterable[Draft]:
    """Groups of rows, each starting with the header row so it can be read alone."""
    lines = item["text"].split("\n")
    header, rows = lines[0], lines[1:] or [""]
    if count_tokens(header) > config.max_tokens // 2:
        header, rows = "", lines
    budget = config.max_tokens - count_tokens(header)
    group: list[str] = []
    size = 0

    def make(body: list[str]) -> Draft:
        content = "\n".join(filter(None, [header, *body]))
        return Draft(
            content, item["page"], item["page"], list(path), path[-1] if path else None, "table"
        )

    for row in rows:
        pieces = [row]
        if count_tokens(row) > budget:
            pieces = [
                " ".join(u[0] for u in w)
                for w in _pack(list(_units(row, item["page"], budget)), ChunkConfig(budget, 0))
            ]
        for piece in pieces:
            cost = count_tokens(piece)
            if group and size + cost > budget:
                yield make(group)
                group, size = [], 0
            group.append(piece)
            size += cost
    if group:
        yield make(group)


class StructureAwareChunker:
    """Follows headings: a chunk never spans two sections, and tables stay tables."""

    version = "structure-1"

    def chunk(self, blocks: list[Block], config: ChunkConfig) -> list[Draft]:
        drafts: list[Draft] = []
        headings: list[tuple[int, str]] = []
        pending: list[Unit] = []

        def flush() -> None:
            path = [title for _, title in headings]
            drafts.extend(_draft(window, path) for window in _pack(pending, config))
            pending.clear()

        for item in blocks:
            if item["type"] == "heading":
                flush()
                level = item.get("level") or 1
                while headings and headings[-1][0] >= level:
                    headings.pop()
                headings.append((level, item["text"][:200]))
            elif item["type"] == "table":
                flush()
                drafts.extend(_table_drafts(item, [t for _, t in headings], config))
            else:
                pending.extend(_units(item["text"], item["page"], config.max_tokens))
        flush()
        # A document of headings only (a slide deck outline) must still be searchable.
        if not drafts and blocks:
            units = [u for b in blocks for u in _units(b["text"], b["page"], config.max_tokens)]
            drafts = [_draft(window, []) for window in _pack(units, config)]
        return drafts


class FixedTokenChunker:
    """Baseline for evaluation: ignores structure."""

    version = "fixed-1"

    def chunk(self, blocks: list[Block], config: ChunkConfig) -> list[Draft]:
        units = [
            (word, b["page"], count_tokens(word))
            for b in blocks
            for piece in _units(b["text"], b["page"], config.max_tokens)
            for word in piece[0].split()
        ]
        return [_draft(window, []) for window in _pack(units, config)]


DEFAULT_CHUNKER: Chunker = StructureAwareChunker()
