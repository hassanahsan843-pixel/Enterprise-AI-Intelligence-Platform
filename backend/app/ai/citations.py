"""Checks each sentence of an answer against the source it cites. The model is never trusted
to say where something came from."""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.ai.query import keywords

MARKER = re.compile(r"\[S(\d+)\]")
_SENTENCE_END = re.compile(r"(?<=[.!?。])(?:\s*\[S\d+\])*(?=\s+(?!\[S\d)|$)|\n+")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_WORDS_AS_NUMBERS = {
    word: str(n)
    for n, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve".split()
    )
}


@dataclass(frozen=True)
class Passage:
    label: str  # S1, S2, ...
    text: str


@dataclass(frozen=True)
class Checked:
    text: str  # the sentence with only valid markers
    labels: tuple[str, ...]
    quote: str  # the source sentence that supports it best
    support: float


def split(buffer: str) -> tuple[list[str], str]:
    """Complete sentences, and the unfinished remainder. A marker after the full stop
    belongs to the sentence before it."""
    done, start = [], 0
    for end in _SENTENCE_END.finditer(buffer):
        # At the end of the buffer a marker may still be on its way.
        if end.end() == len(buffer) and not buffer.endswith("\n"):
            break
        piece = buffer[start : end.end()].strip()
        if piece:
            done.append(piece)
        start = end.end()
    return done, buffer[start:]


def numbers(value: str) -> set[str]:
    found = {n.replace(",", "") for n in _NUMBER.findall(MARKER.sub("", value))}
    return found | {
        _WORDS_AS_NUMBERS[w] for w in re.findall(r"[a-z]+", value.lower()) if w in _WORDS_AS_NUMBERS
    }


def _stems(value: str) -> set[str]:
    return {w[:5] for w in keywords(MARKER.sub("", value)) if not w.isdigit()}


def overlap(claim: str, source: str) -> float:
    """Share of the claim's content words that the source also uses."""
    wanted = _stems(claim)
    return len(wanted & _stems(source)) / len(wanted) if wanted else 0.0


def _best_quote(claim: str, source: str) -> str:
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", source) if s.strip()]
    return max(sentences, key=lambda s: overlap(claim, s), default="")[:500]


def check(sentence: str, passages: Sequence[Passage], threshold: float) -> Checked | None:
    """None when nothing supports the sentence. Every number must appear in the supporting
    passages, so "20 days" cannot pass on a source that says 25."""
    by_label = {p.label: p for p in passages}
    cited = [label for n in MARKER.findall(sentence) if (label := f"S{n}") in by_label]
    bare = " ".join(MARKER.sub("", sentence).split())
    bare = re.sub(r"\s+([.,;:!?])", r"\1", bare)
    if not keywords(bare):
        return None

    def support(labels: Sequence[str]) -> float:
        text = "\n".join(by_label[label].text for label in labels)
        if not numbers(bare) <= numbers(text):
            return 0.0
        return overlap(bare, text)

    labels = list(dict.fromkeys(cited))
    score = support(labels) if labels else 0.0
    if score < threshold:  # a wrong or missing marker: find the passage that does say it
        best = max(passages, key=lambda p: support([p.label]), default=None)
        if best is None or support([best.label]) < threshold:
            return None
        labels, score = [best.label], support([best.label])
    stripped = bare.rstrip(".!?")
    end = bare[len(stripped) :] or "."
    marked = stripped.rstrip(",;: ")  # "each year, [S1]." loses the stray comma
    quote = _best_quote(bare, by_label[labels[0]].text)
    return Checked(
        f"{marked} {''.join(f'[{label}]' for label in labels)}{end}",
        tuple(labels),
        quote,
        round(score, 3),
    )
