import pytest

from app.domain.lifecycle import (
    PROCESSING,
    TRANSITIONS,
    DocumentStatus,
    IllegalTransition,
    is_retrievable,
    transition,
)

S = DocumentStatus
ALL_EDGES = [(a, b) for a in S for b in S]


@pytest.mark.parametrize(("current", "target"), ALL_EDGES)
def test_every_edge(current: DocumentStatus, target: DocumentStatus) -> None:
    if target in TRANSITIONS[current]:
        assert transition(current, target) is target
    else:
        with pytest.raises(IllegalTransition):
            transition(current, target)


def test_happy_path_reaches_published() -> None:
    status = S.UPLOADED
    for step in (S.VALIDATING, *PROCESSING, S.PUBLISHED):
        status = transition(status, step)
    assert is_retrievable(status)


def test_publishing_cannot_skip_stages() -> None:
    for status in (S.UPLOADED, S.VALIDATING, *PROCESSING[:-1]):
        assert S.PUBLISHED not in TRANSITIONS[status]


def test_deleted_is_terminal() -> None:
    assert TRANSITIONS[S.DELETED] == frozenset()


@pytest.mark.parametrize("status", [s for s in S if s not in (S.PUBLISHED, S.UPDATING)])
def test_unpublished_documents_are_not_retrievable(status: DocumentStatus) -> None:
    assert not is_retrievable(status)
