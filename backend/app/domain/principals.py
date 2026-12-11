"""Principal strings used to match users against document access lists. No I/O."""

from collections.abc import Iterable
from uuid import UUID

EVERYONE = "tenant:*"
_PREFIX = {"user": "user", "group": "group", "department": "dept", "role": "role"}


def principal(kind: str, identifier: UUID | None) -> str:
    if kind == "tenant":
        return EVERYONE
    if identifier is None:
        raise ValueError(f"principal of type {kind} needs an id")
    return f"{_PREFIX[kind]}:{identifier}"


def document_principals(owner_id: UUID, entries: Iterable[tuple[str, UUID | None]]) -> list[str]:
    """What is stored on a document's chunks. The owner can always read their document."""
    return sorted({principal("user", owner_id)} | {principal(k, i) for k, i in entries})


def subject_principals(
    user_id: UUID,
    department_id: UUID | None,
    group_ids: Iterable[UUID],
    role_ids: Iterable[UUID],
) -> frozenset[str]:
    result = {EVERYONE, principal("user", user_id)}
    if department_id is not None:
        result.add(principal("department", department_id))
    result.update(principal("group", g) for g in group_ids)
    result.update(principal("role", r) for r in role_ids)
    return frozenset(result)
