"""Cleaning, language and sensitive-data detection, and simple classification. No I/O."""

import re
import unicodedata
from collections import Counter
from typing import Any

Block = dict[str, Any]

_PAGE_NUMBER = re.compile(r"^\s*(page\s+)?\d{1,4}(\s*(of|/)\s*\d{1,4})?\s*$", re.IGNORECASE)
_HYPHEN_BREAK = re.compile(r"([a-z])-\n([a-z])")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b\ufeff]")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", _CONTROL.sub("", text))
    text = _HYPHEN_BREAK.sub(r"\1\2", text.replace("\r\n", "\n"))
    lines = (" ".join(line.split()) for line in text.split("\n"))
    return "\n".join(line for line in lines if line).strip()


def _signature(text: str) -> str:
    return re.sub(r"\d+", "#", text.lower())


def clean(blocks: list[Block], page_count: int) -> list[Block]:
    """Normalize text and drop page numbers and lines repeated on most pages."""
    result = []
    for item in blocks:
        text = item["text"] if item["type"] == "table" else normalize(item["text"])
        if item["type"] == "table":
            text = _CONTROL.sub("", unicodedata.normalize("NFKC", text))
        if text and not _PAGE_NUMBER.match(text):
            result.append({**item, "text": text})
    if page_count < 3:
        return result
    # Headers and footers sit first or last on a page, are short, and recur.
    edges: dict[int, list[Block]] = {}
    for item in result:
        edges.setdefault(item["page"], []).append(item)
    seen: Counter[str] = Counter()
    for items in edges.values():
        seen.update({_signature(i["text"]) for i in (items[0], items[-1]) if len(i["text"]) < 120})
    repeated = {s for s, count in seen.items() if count > page_count * 0.6}
    return [i for i in result if i["type"] == "table" or _signature(i["text"]) not in repeated]


_ENGLISH = frozenset(
    "the and of to in is are for that with this be on as by or from will must may".split()
)


def detect_language(text: str) -> str:
    """'en' enables English stemming in search; everything else is indexed unstemmed."""
    words = re.findall(r"[^\W\d_]+", text[:20_000].lower())
    if not words:
        return "und"
    return "en" if sum(w in _ENGLISH for w in words) / len(words) > 0.08 else "und"


def _luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char) * (2 if index % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def _iban(value: str) -> bool:
    compact = value.replace(" ", "")
    rearranged = compact[4:] + compact[:4]
    return int("".join(str(int(c, 36)) for c in rearranged)) % 97 == 1


_PII = {
    "email": (re.compile(r"\b[\w.+-]+@[\w-]+(\.[\w-]+)+\b"), None),
    "phone": (re.compile(r"(?<![\w+])\+\d[\d ()-]{8,16}\d\b"), None),
    "credit_card": (
        re.compile(r"\b(?:\d[ -]?){13,19}\b"),
        lambda m: 13 <= len(d := re.sub(r"\D", "", m)) <= 19 and _luhn(d),
    ),
    "iban": (re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b"), _iban),
    "us_ssn": (re.compile(r"\b(?!000|666|9)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b"), None),
    "national_id": (re.compile(r"\b\d{5}-\d{7}-\d\b"), None),
}


def find_pii(text: str) -> dict[str, int]:
    """Count sensitive values by type. The values themselves are never returned."""
    counts = {}
    for name, (pattern, valid) in _PII.items():
        found = sum(1 for m in pattern.finditer(text) if valid is None or valid(m.group()))
        if found:
            counts[name] = found
    return counts


_TYPES = {
    "contract": r"contract|agreement|nda",
    "policy": r"policy|handbook|guideline",
    "invoice": r"invoice|receipt",
    "report": r"report|review",
    "payroll": r"payroll|salary",
}


def guess_document_type(filename: str, title: str) -> str | None:
    haystack = f"{filename} {title}".lower().replace("_", " ").replace("-", " ")
    for name, pattern in _TYPES.items():
        if re.search(rf"\b({pattern})\b", haystack):
            return name
    return None
