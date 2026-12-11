"""Document lifecycle as a pure transition table. No I/O."""

from enum import StrEnum


class DocumentStatus(StrEnum):
    UPLOADED = "uploaded"
    VALIDATING = "validating"
    REJECTED = "rejected"
    QUEUED = "queued"
    EXTRACTING = "extracting"
    CLEANING = "cleaning"
    CLASSIFYING = "classifying"
    CHUNKING = "chunking"
    EMBEDDING = "embedding"
    INDEXING = "indexing"
    QUALITY_CHECK = "quality_check"
    PUBLISHED = "published"
    UPDATING = "updating"
    FAILED = "failed"
    DELETING = "deleting"
    DELETED = "deleted"


S = DocumentStatus

PROCESSING = (
    S.QUEUED,
    S.EXTRACTING,
    S.CLEANING,
    S.CLASSIFYING,
    S.CHUNKING,
    S.EMBEDDING,
    S.INDEXING,
    S.QUALITY_CHECK,
)


def _build() -> dict[S, frozenset[S]]:
    allowed: dict[S, set[S]] = {status: set() for status in S}
    allowed[S.UPLOADED] |= {S.VALIDATING}
    allowed[S.VALIDATING] |= {S.QUEUED, S.REJECTED, S.FAILED}
    for current, following in zip(PROCESSING, (*PROCESSING[1:], S.PUBLISHED), strict=True):
        allowed[current] |= {following, S.FAILED}
    # Encrypted or corrupt files are only discovered when the parser opens them.
    allowed[S.EXTRACTING] |= {S.REJECTED}
    allowed[S.FAILED] |= {S.QUEUED}
    # A new version keeps the old one searchable; success or failure returns to published.
    allowed[S.PUBLISHED] |= {S.UPDATING}
    allowed[S.UPDATING] |= {S.PUBLISHED}
    # Anything not already being deleted can be deleted.
    for status in S:
        if status not in (S.DELETING, S.DELETED):
            allowed[status].add(S.DELETING)
    allowed[S.DELETING] |= {S.DELETED}
    return {status: frozenset(targets) for status, targets in allowed.items()}


TRANSITIONS = _build()


class IllegalTransition(ValueError):
    def __init__(self, current: DocumentStatus, target: DocumentStatus) -> None:
        super().__init__(f"illegal document transition: {current} -> {target}")
        self.current = current
        self.target = target


def transition(current: DocumentStatus, target: DocumentStatus) -> DocumentStatus:
    if target not in TRANSITIONS[current]:
        raise IllegalTransition(current, target)
    return target


def is_retrievable(status: DocumentStatus) -> bool:
    """Updating documents keep serving their previous published version."""
    return status in (S.PUBLISHED, S.UPDATING)
