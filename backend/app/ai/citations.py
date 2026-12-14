"""Checks each sentence of an answer against the source it cites. The model is never trusted
to say where something came from, or that its source says what it claims.

A sentence is released only if every claim in it is supported:

1. Split the sentence into atomic claims ("A and B" becomes A, B).
2. Resolve the citation markers to retrieved passages; unknown markers are ignored.
3. Align each claim with the passage sentence (or two neighbouring sentences) that says it.
4. Check entailment against that sentence, not the whole passage:
   - enough of the claim's content words are there (lexical support);
   - every number is there, with the same unit and the same bound ("at least 10 days" is
     not "within 10 days"); months and weekdays match;
   - negation agrees ("may not" is not "may");
   - the claim is not stronger than the source (source "may", claim "must" or "always";
     source "some", claim "all");
   - no word is swapped for its opposite (approved/rejected, paid/unpaid, before/after);
   - the two parties of an action are not swapped ("managers approve employees' requests"
     is not "employees approve managers' requests").
5. If the claim passes on one passage, other passages that say something incompatible about
   the same thing are reported as conflicts.

This is a rule-based entailment check: fast, deterministic and explainable, with no model to
download. It is measured on evaluation/citations (adversarial and paraphrased claims) and is
not a proof of meaning: it can still miss a claim that is misleading in a way no rule covers.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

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
_ORDINALS = {
    word: str(n)
    for n, word in enumerate(
        "zeroth first second third fourth fifth sixth seventh eighth ninth tenth eleventh "
        "twelfth".split()
    )
    if n
}
_TOKEN = re.compile(r"[a-z]+(?:-[a-z]+)*|\d+(?:[.,]\d+)*|%|€|\$|£")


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
    conflicts: tuple[str, ...] = ()  # other passages that disagree on the same point


@dataclass(frozen=True)
class Verdict:
    """The outcome for one claim: supported, or the first reason it is not."""

    supported: bool
    reason: str
    label: str = ""
    quote: str = ""
    support: float = 0.0
    conflicts: tuple[str, ...] = field(default=())


# --- splitting --------------------------------------------------------------------------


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


_CLAIM_BREAK = re.compile(r";\s+|,?\s+(?:and|but|while|whereas|although)\s+|,\s+however,?\s+")


def claims(sentence: str) -> list[str]:
    """Atomic claims. A conjunction splits only when both sides say something on their own,
    so "employees and contractors get 25 days" stays one claim."""
    parts = [sentence]
    for _ in range(4):  # at most five claims per sentence
        changed = False
        for index, part in enumerate(parts):
            for match in _CLAIM_BREAK.finditer(part):
                left, right = part[: match.start()], part[match.end() :]
                if len(keywords(left)) >= 3 and len(keywords(right)) >= 3:
                    parts[index : index + 1] = [left.strip(" ,"), right.strip(" ,")]
                    changed = True
                    break
            if changed:
                break
        if not changed:
            break
    return [p for p in parts if keywords(p)]


def _source_spans(text: str) -> list[str]:
    """Sentences and table rows of a passage, plus each pair of neighbours, so a claim
    that combines two adjacent sentences can still be matched."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]
    pairs = [f"{a} {b}" for a, b in zip(sentences, sentences[1:], strict=False)]
    return sentences + pairs


# --- words, numbers and their meaning ---------------------------------------------------


def _normal(value: str) -> str:
    value = MARKER.sub("", value).lower().replace("’", "'")
    value = re.sub(r"\bcan't\b|\bcannot\b", "can not", value)
    value = re.sub(r"\bwon't\b", "will not", value)
    value = re.sub(r"n't\b", " not", value)
    return value


def _tokens(value: str) -> list[str]:
    return _TOKEN.findall(_normal(value))


def numbers(value: str) -> set[str]:
    found = {n.replace(",", "") for n in _NUMBER.findall(MARKER.sub("", value))}
    words = re.findall(r"[a-z]+", value.lower())
    return (
        found
        | {_WORDS_AS_NUMBERS[w] for w in words if w in _WORDS_AS_NUMBERS}
        | {_ORDINALS[w] for w in words if w in _ORDINALS}
    )


def _stems(value: str) -> set[str]:
    return {w[:5] for w in keywords(MARKER.sub("", value)) if not w.isdigit()}


def overlap(claim: str, source: str) -> float:
    """Share of the claim's content words that the source also uses."""
    wanted = _stems(claim)
    return len(wanted & _stems(source)) / len(wanted) if wanted else 0.0


_UNITS = {
    "day": "day", "days": "day", "working-day": "day", "weeks": "week", "week": "week",
    "month": "month", "months": "month", "year": "year", "years": "year", "hour": "hour",
    "hours": "hour", "minute": "minute", "minutes": "minute", "%": "%", "percent": "%",
    "per-cent": "%", "euro": "eur", "euros": "eur", "eur": "eur", "€": "eur", "dollar": "usd",
    "dollars": "usd", "usd": "usd", "$": "usd", "pound": "gbp", "pounds": "gbp", "gbp": "gbp",
    "£": "gbp", "employees": "people", "people": "people", "staff": "people",
}  # fmt: skip
_CURRENCY_FIRST = {"€", "$", "£"}
_LOWER = ("at least", "minimum", "minimum of", "no less than", "not less than", "more than",
          "over", "above", "exceeding", "after", "from", "starting", "or more",
          "and above")  # fmt: skip
_UPPER = ("at most", "maximum", "maximum of", "up to", "no more than", "not more than", "within",
          "less than", "under", "below", "before", "by", "until", "or less", "or fewer",
          "and below")  # fmt: skip


def _quantities(value: str) -> list[tuple[str, str, str]]:
    """(number, unit, bound) for every number: bound is "lower", "upper" or ""."""
    text = _normal(value)
    for word, digit in (_WORDS_AS_NUMBERS | _ORDINALS).items():
        text = re.sub(rf"\b{word}\b", digit, text)
    tokens = _tokens(text)
    found = []
    for index, token in enumerate(tokens):
        if not token[0].isdigit():
            continue
        number = token.replace(",", "")
        unit = ""
        after = tokens[index + 1 : index + 3]
        if after and after[0] in _UNITS:
            unit = _UNITS[after[0]]
        elif (
            len(after) > 1
            and after[1] in _UNITS
            and after[0] in ("working", "calendar", "business", "full")
        ):
            unit = _UNITS[after[1]]
        elif index and tokens[index - 1] in _CURRENCY_FIRST:
            unit = _UNITS[tokens[index - 1]]
        before = " ".join(tokens[max(0, index - 3) : index])
        tail = " ".join(tokens[index + 1 : index + 5])
        bound = ""
        if any(before.endswith(p) for p in _LOWER) or any(
            f" {p}" in f" {tail}" for p in ("or more", "and above")
        ):
            bound = "lower"
        if any(before.endswith(p) for p in _UPPER) or any(
            f" {p}" in f" {tail}" for p in ("or less", "or fewer", "and below")
        ):
            bound = "upper" if not bound else ""
        found.append((number, unit, bound))
    return found


_NEGATION = {"not", "no", "never", "none", "neither", "nor", "without", "nobody", "nothing"}
_WEAK = {"may", "can", "could", "might", "optional", "allowed", "permitted", "eligible",
         "possibly", "usually", "typically", "generally", "often", "sometimes", "some",
         "most", "many", "several", "discretion", "request", "apply", "up"}  # fmt: skip
_UNIVERSAL = {"all", "every", "each", "always", "any", "everyone", "everybody", "entire", "whole"}
_PARTIAL = {"some", "most", "many", "several", "certain", "usually", "often", "sometimes",
            "few", "part", "partly", "partial", "selected", "eligible"}  # fmt: skip
_OPPOSITES = [
    ("approved", "rejected"), ("approve", "reject"), ("approval", "rejection"),
    ("accept", "decline"), ("accepted", "declined"), ("allowed", "prohibited"),
    ("allowed", "forbidden"), ("permitted", "prohibited"), ("permitted", "forbidden"),
    ("required", "optional"), ("mandatory", "optional"), ("mandatory", "voluntary"),
    ("paid", "unpaid"), ("include", "exclude"), ("included", "excluded"),
    ("increase", "decrease"), ("increased", "decreased"), ("increases", "decreases"),
    ("raise", "cut"), ("higher", "lower"), ("more", "less"), ("more", "fewer"),
    ("maximum", "minimum"), ("before", "after"), ("earliest", "latest"), ("first", "last"),
    ("start", "end"), ("starts", "ends"), ("open", "closed"), ("opens", "closes"),
    ("full-time", "part-time"), ("internal", "external"), ("permanent", "temporary"),
    ("employer", "employee"), ("granted", "denied"), ("grant", "deny"), ("gross", "net"),
    ("annual", "monthly"), ("annually", "monthly"), ("weekly", "monthly"), ("daily", "weekly"),
    ("eligible", "ineligible"), ("taxable", "tax-free"), ("refundable", "non-refundable"),
    ("upper", "lower"), ("senior", "junior"), ("online", "in-person"), ("remote", "on-site"),
]  # fmt: skip


def _forms(word: str) -> set[str]:
    return {word, f"{word}s", f"{word}d", f"{word}ed", f"{word}es"}


_PAIRS = [(_forms(a), _forms(b)) for a, b in _OPPOSITES] + [
    ({"must"}, {"optional", "optionally"}),
    ({"required", "mandatory"}, {"optionally"}),
]
_PERIOD = {
    "hour": "hour", "hourly": "hour", "day": "day", "daily": "day", "week": "week",
    "weekly": "week", "month": "month", "monthly": "month", "year": "year", "yearly": "year",
    "annual": "year", "annually": "year",
}  # fmt: skip
_ORDER = {"before", "after", "prior", "following"}
_ABSOLUTE = {"always", "guaranteed", "guarantee", "guarantees", "automatically", "certainly",
             "definitely"}  # fmt: skip
_OBLIGATION = {"must", "required", "require", "requires", "mandatory", "shall", "obliged",
               "obligatory", "will", "need", "needs"}  # fmt: skip
_ROLE_SYNONYMS = {"staff": "employee", "company": "employer", "lead": "manager"}
_CALENDAR = set(
    "january february march april may june july august september october november december "
    "monday tuesday wednesday thursday friday saturday sunday".split()
)
_ROLES = set(
    "employee employees manager managers employer company supervisor supervisors hr staff "
    "contractor contractors customer customers supplier suppliers vendor vendors director "
    "directors team lead leads auditor auditors applicant applicants tenant tenants "
    "administrator administrators".split()
)


def _negated(words: Iterable[str]) -> bool:
    return sum(1 for w in words if w in _NEGATION) % 2 == 1


def _role_order(words: list[str]) -> list[str]:
    seen: list[str] = []
    for w in words:
        if w not in _ROLES:
            continue
        stem = _ROLE_SYNONYMS.get(w, w)
        stem = _ROLE_SYNONYMS.get(stem.rstrip("s"), stem.rstrip("s"))
        if stem not in seen:
            seen.append(stem)
    return seen


def _periods(words: Iterable[str]) -> set[str]:
    return {_PERIOD[w.rstrip("s") if w.rstrip("s") in _PERIOD else w] for w in words
            if w in _PERIOD or w.rstrip("s") in _PERIOD}  # fmt: skip


def entails(claim: str, source: str, threshold: float) -> tuple[bool, str, float]:
    """Whether the source sentence supports the claim, the first reason it does not, and the
    lexical support score."""
    score = overlap(claim, source)
    if score < threshold:
        return False, "not_stated", score
    claim_words, source_words = _tokens(claim), _tokens(source)
    claim_set, source_set = set(claim_words), set(source_words)

    if not numbers(claim) <= numbers(source):
        return False, "number", score
    source_quantities = _quantities(source)
    for number, unit, bound in _quantities(claim):
        same = [q for q in source_quantities if q[0] == number]
        if unit and same and all(q[1] and q[1] != unit for q in same):
            return False, "unit", score
        if bound and same and not any(q[2] == bound for q in same):
            return False, "bound", score
    if (claim_set & _CALENDAR) - source_set and (source_set & _CALENDAR - {"may"}):
        return False, "date", score
    if not _periods(claim_set) <= _periods(source_set):
        return False, "period", score
    if (claim_set & _ORDER) - source_set:
        return False, "order", score
    if _negated(claim_words) != _negated(source_words):
        return False, "negation", score
    for one, other in _PAIRS:
        for side, opposite in ((one, other), (other, one)):
            said = sum(w in side for w in claim_words)
            if said and not source_set & side and source_set & opposite:
                return False, "opposite", score
            # "internal ... before external" turned into "external ... before external"
            if said > sum(w in side for w in source_words) and sum(
                w in opposite for w in claim_words
            ) < sum(w in opposite for w in source_words):
                return False, "opposite", score
    for word in claim_set ^ source_set:  # paid/unpaid, used/unused, refundable/non-refundable
        for prefix in ("un", "non-", "non", "in", "ir", "il", "dis"):
            base = word[len(prefix) :] if word.startswith(prefix) else None
            if base and len(base) > 3 and base in claim_set ^ source_set:
                return False, "opposite", score
    if (claim_set & _ABSOLUTE) - source_set:
        return False, "stronger", score
    if claim_set & _OBLIGATION - source_set and not source_set & _OBLIGATION - {"will"}:
        if source_set & _WEAK:
            return False, "stronger", score
    if claim_set & _UNIVERSAL and source_set & _PARTIAL and not source_set & _UNIVERSAL:
        return False, "quantifier", score
    claim_roles, source_roles = _role_order(claim_words), _role_order(source_words)
    if set(claim_roles) - set(source_roles):
        return False, "roles", score
    shared = [r for r in claim_roles if r in source_roles]
    passive = "by" in claim_set or "by" in source_set
    if len(shared) >= 2 and not passive:
        if [r for r in source_roles if r in shared] != shared:
            return False, "roles", score
    return True, "", score


# --- the verifier -----------------------------------------------------------------------


def verify(
    claim: str, passages: Sequence[Passage], cited: Sequence[str], threshold: float
) -> Verdict:
    """Check one claim. Cited passages are tried first; when none supports the claim, the
    passage that does is used instead (the model often cites the wrong source)."""
    order = list(dict.fromkeys([*cited, *(p.label for p in passages)]))
    by_label = {p.label: p for p in passages}
    best_reason, best_score = "not_stated", 0.0
    for label in order:
        spans = _source_spans(by_label[label].text)
        ranked = sorted(spans, key=lambda s: overlap(claim, s), reverse=True)[:6]
        for span in ranked:
            ok, reason, score = entails(claim, span, threshold)
            if ok:
                conflicts = _conflicts(claim, label, passages, threshold)
                return Verdict(True, "", label, span[:500], round(score, 3), conflicts)
            if score >= best_score and reason != "not_stated" or best_reason == "not_stated":
                best_reason, best_score = reason, max(best_score, score)
    return Verdict(False, best_reason, support=round(best_score, 3))


def _conflicts(
    claim: str, label: str, passages: Sequence[Passage], threshold: float
) -> tuple[str, ...]:
    """Other passages that talk about the same thing with a different number for it."""
    wanted = {(n, u) for n, u, _ in _quantities(claim) if u}
    if not wanted:
        return ()
    found = []
    for passage in passages:
        if passage.label == label:
            continue
        for span in _source_spans(passage.text):
            if overlap(claim, span) < max(threshold, 0.6):
                continue
            theirs = {(n, u) for n, u, _ in _quantities(span) if u}
            units = {u for _, u in wanted}
            if any(u in units for _, u in theirs) and not wanted & theirs:
                found.append(passage.label)
                break
    return tuple(found)


def check(sentence: str, passages: Sequence[Passage], threshold: float) -> Checked | None:
    """The sentence with corrected markers, or None when any claim in it is unsupported."""
    by_label = {p.label: p for p in passages}
    cited = [label for n in MARKER.findall(sentence) if (label := f"S{n}") in by_label]
    bare = " ".join(MARKER.sub("", sentence).split())
    bare = re.sub(r"\s+([.,;:!?])", r"\1", bare)
    if not keywords(bare) or not passages:
        return None
    verdicts = [verify(claim, passages, cited, threshold) for claim in claims(bare)]
    if not verdicts or not all(v.supported for v in verdicts):
        return None
    labels = tuple(dict.fromkeys(v.label for v in verdicts))
    conflicts = tuple(dict.fromkeys(c for v in verdicts for c in v.conflicts if c not in labels))
    stripped = bare.rstrip(".!?")
    end = bare[len(stripped) :] or "."
    marked = stripped.rstrip(",;: ")  # "each year, [S1]." loses the stray comma
    return Checked(
        f"{marked} {''.join(f'[{label}]' for label in labels)}{end}",
        labels,
        verdicts[0].quote,
        min(v.support for v in verdicts),
        conflicts,
    )
