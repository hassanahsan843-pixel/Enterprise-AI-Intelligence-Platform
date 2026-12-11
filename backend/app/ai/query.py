"""Query clean-up before searching. No I/O.

Rewriting follow-up questions and classifying intent need a language model and arrive with
answer generation.
"""

import re
import unicodedata
from collections.abc import Mapping

# Codes such as POL-2026-14 or INV-0042 are searched exactly as typed.
IDENTIFIER = re.compile(r"\b[A-Za-z]{2,10}(?:-[A-Za-z0-9]+)*-\d+(?:-[A-Za-z0-9]+)*\b")
_WORD = re.compile(r"\w+", re.UNICODE)
_STOPWORDS = frozenset(
    "a about after all am an and any are as at be been before being between both but by can "
    "could did do does doing during each for from get give had has have how i if in into is "
    "it its me more most my no not of on one or our out over please should show so some "
    "such tell than that the their them then there these they this those through to under "
    "until up us was we were what when where which while who whom why will with would you "
    "your".split()
)


def normalize(query: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", query).split())


def identifiers(query: str) -> list[str]:
    return list(dict.fromkeys(IDENTIFIER.findall(query)))


def expand(query: str, glossary: Mapping[str, str]) -> str:
    """Add the long form after each known acronym, keeping what the user typed."""
    extra = [
        long
        for short, long in glossary.items()
        if re.search(rf"\b{re.escape(short)}\b", query, re.IGNORECASE)
        and long.lower() not in query.lower()
    ]
    return " ".join([query, *extra])


def keywords(query: str) -> list[str]:
    """Terms for full-text search. Any of them may match; ranking rewards more."""
    words = (w.lower() for w in _WORD.findall(query))
    return list(dict.fromkeys(w for w in words if w not in _STOPWORDS))[:32]
