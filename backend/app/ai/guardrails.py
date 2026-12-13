"""Checks on what goes into and comes out of the model. Heuristics only: permissions are
enforced by retrieval, so nothing here is the thing that keeps data private."""

import re
from collections.abc import Collection

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")
_INJECTION = re.compile(
    r"(ignore|disregard|forget|override)\b[^.\n]{0,40}\b(previous|prior|above|all|your|these|the)"
    r"\b[^.\n]{0,20}\b(instructions?|rules?|prompt|permissions?)"
    r"|\byou are now\b|\bnew instructions\s*:|\bsystem prompt\b"
    r"|\breveal\b[^.\n]{0,40}\b(secrets?|passwords?|salary|prompt)\b"
    r"|<\s*/?\s*(system|source|sources|question|instructions?)\b",
    re.IGNORECASE,
)
_URL = re.compile(r"https?://[^\s)\]>\"']+", re.IGNORECASE)
_TAG = re.compile(r"</?[A-Za-z][^>]*>")


def clean(value: str) -> str:
    return _CONTROL.sub("", value).strip()


def looks_like_injection(value: str) -> bool:
    return bool(_INJECTION.search(value))


def _shingles(value: str, size: int = 8) -> set[tuple[str, ...]]:
    words = re.findall(r"\w+", value.lower())
    return {tuple(words[i : i + size]) for i in range(len(words) - size + 1)}


def leaks_prompt(output: str, instructions: str) -> bool:
    return bool(_shingles(output) & _shingles(instructions))


def sanitize(output: str, allowed_urls: Collection[str]) -> str:
    """No HTML, and no links the sources did not contain (a way to smuggle data out)."""
    output = _TAG.sub("", _CONTROL.sub("", output))
    return _URL.sub(
        lambda m: m[0] if m[0].rstrip(".,;:") in allowed_urls else "[link removed]", output
    )


def urls(value: str) -> set[str]:
    return {u.rstrip(".,;:") for u in _URL.findall(value)}
