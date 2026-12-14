"""The citation verifier against hand-written misleading and faithful claims
(evaluation/citations/build.py). The dev split was used to write the rules; the held-out
split was not, so its floor is lower and is the number that is reported."""

import json
from collections import Counter
from pathlib import Path

import pytest

from app.ai import citations
from app.ai.citations import Passage

ROWS = [
    json.loads(line)
    for line in (Path(__file__).parents[1] / "data/citation_claims.jsonl").read_text().splitlines()
]


def _score(split: str) -> tuple[float, float, list[str]]:
    caught = accepted = misleading = supported = 0
    misses = []
    for row in (r for r in ROWS if r["split"] == split):
        passed = citations.check(f"{row['claim']} [S1]", [Passage("S1", row["source"])], 0.5)
        if row["label"] == "misleading":
            misleading += 1
            caught += passed is None
        else:
            supported += 1
            accepted += passed is not None
        if (passed is None) != (row["label"] == "misleading"):
            misses.append(f"{row['category']}: {row['claim']}")
    return caught / misleading, accepted / supported, misses


def test_the_acceptance_set_has_over_100_misleading_claims() -> None:
    kinds = Counter(r["category"] for r in ROWS if r["label"] == "misleading")
    assert sum(kinds.values()) >= 100
    assert len(kinds) >= 9


@pytest.mark.parametrize(("split", "catch", "accept"), [("dev", 1.0, 1.0), ("held_out", 0.95, 0.8)])
def test_misleading_claims_are_refused(split: str, catch: float, accept: float) -> None:
    caught, accepted, misses = _score(split)
    assert caught >= catch and accepted >= accept, misses


def test_claims_are_split_only_where_both_sides_stand_alone() -> None:
    assert citations.claims("Employees and contractors get 25 days of leave.") == [
        "Employees and contractors get 25 days of leave."
    ]
    assert citations.claims(
        "Leave is 25 days per year, and sick notes are needed from the fourth day."
    ) == ["Leave is 25 days per year", "sick notes are needed from the fourth day."]


def test_one_unsupported_claim_sinks_the_sentence() -> None:
    passages = [
        Passage("S1", "Employees receive 25 days of paid annual leave per year."),
        Passage("S2", "A doctor's note is required from the fourth day of sickness."),
    ]
    both = (
        "Employees receive 25 days of paid annual leave per year, "
        "and a doctor's note is required from the fourth day of sickness."
    )
    checked = citations.check(both, passages, 0.5)
    assert checked is not None and checked.labels == ("S1", "S2")
    wrong = both.replace("fourth", "second")
    assert citations.check(wrong, passages, 0.5) is None


def test_disagreeing_sources_are_reported() -> None:
    passages = [
        Passage("S1", "The travel allowance is 40 euros per day."),
        Passage("S2", "From March the travel allowance is 45 euros per day."),
    ]
    checked = citations.check("The travel allowance is 40 euros per day [S1].", passages, 0.5)
    assert checked is not None and checked.conflicts == ("S2",)


def test_each_reason_is_named() -> None:
    source = "Managers may approve remote work for up to two days a week."
    assert citations.entails(
        "Managers may approve remote work for up to two days a week.", source, 0.5
    )[0]
    for claim, reason in [
        ("Managers may approve remote work for up to three days a week.", "number"),
        ("Managers must approve remote work for up to two days a week.", "stronger"),
        ("Managers may not approve remote work for up to two days a week.", "negation"),
        ("Managers may reject remote work for up to two days a week.", "opposite"),
        ("Pizza is served on Fridays.", "not_stated"),
    ]:
        assert citations.entails(claim, source, 0.5)[1] == reason, claim
    verdict = citations.verify("Pizza is served on Fridays.", [Passage("S1", source)], ["S1"], 0.5)
    assert not verdict.supported and verdict.reason == "not_stated"
