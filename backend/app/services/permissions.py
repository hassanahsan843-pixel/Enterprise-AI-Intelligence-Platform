"""The single place that decides who may read a document.

A document is readable when it is in the caller's tenant, its classification is within the
caller's clearance, it is granted by its access list or an allow policy, and no deny policy
applies. The same rule exists as a Python check (one object) and as SQL (search and lists);
a property test keeps them equivalent.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    ColumnElement,
    and_,
    cast,
    false,
    func,
    not_,
    null,
    or_,
    select,
    true,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.types import Text

from app.core.context import Subject
from app.domain import policy
from app.domain.lifecycle import DocumentStatus, is_retrievable
from app.domain.principals import document_principals
from app.models.documents import Chunk, Document, DocumentAcl
from app.models.identity import AccessPolicy

RETRIEVABLE = [s.value for s in DocumentStatus if is_retrievable(s)]
Tree = tuple[Any, ...]


@dataclass(frozen=True)
class Rules:
    """Parsed document policies. None marks a stored condition that no longer parses."""

    allow: tuple[Tree | None, ...] = ()
    deny: tuple[Tree | None, ...] = ()


def parse_rules(rows: Iterable[tuple[str, dict[str, Any]]]) -> Rules:
    allow: list[Tree | None] = []
    deny: list[Tree | None] = []
    for effect, condition in rows:
        try:
            tree: Tree | None = policy.parse(condition)
        except policy.InvalidPolicy:
            tree = None
        (allow if effect == "allow" else deny).append(tree)
    return Rules(tuple(allow), tuple(deny))


async def load_rules(db: AsyncSession) -> Rules:
    rows = await db.execute(
        select(AccessPolicy.effect, AccessPolicy.condition).where(
            AccessPolicy.enabled, AccessPolicy.resource_type == "document"
        )
    )
    return parse_rules((effect, condition) for effect, condition in rows)


# --- Python form ---------------------------------------------------------------------


def _attributes(document: Document) -> dict[str, Any]:
    return {name: getattr(document, name) for name in policy.RESOURCE_ATTRS}


def is_readable(
    subject: Subject, document: Document, principals: Iterable[str], rules: Rules
) -> bool:
    if document.tenant_id != subject.tenant_id or document.deleted_at is not None:
        return False
    if document.classification > subject.clearance:
        return False
    resource, who = _attributes(document), subject.attributes()
    for tree in rules.deny:
        # An unparseable deny rule denies everything: fail closed.
        if tree is None or policy.evaluate(tree, resource, who) is not False:
            return False
    if subject.principals & set(principals):
        return True
    return any(t is not None and policy.evaluate(t, resource, who) is True for t in rules.allow)


# --- SQL form ------------------------------------------------------------------------


def _text_array(values: Iterable[str]) -> Any:
    return cast(sorted(values), ARRAY(Text))


def compile_condition(tree: Tree, subject: Subject) -> ColumnElement[bool]:
    head = tree[0]
    if head in ("all", "any"):
        parts = [compile_condition(child, subject) for child in tree[1]]
        return and_(*parts) if head == "all" else or_(*parts)
    if head == "not":
        return not_(compile_condition(tree[1], subject))
    column = getattr(Document, tree[1])
    if head == "is_null":
        return column.is_(None)  # type: ignore[no-any-return]
    if head == "in":
        return column.in_(tree[2])  # type: ignore[no-any-return]
    if head == "intersects":
        return column.overlap(_text_array(tree[2]))  # type: ignore[no-any-return]
    _, _, op, (source, operand) = tree
    expected = subject.attributes()[operand] if source == "subject" else operand
    if expected is None:
        return cast(null(), Boolean)  # unknown, as in the Python form
    comparison: Any = policy.COMPARATORS[op](column, expected)
    return comparison  # type: ignore[no-any-return]


def _ids(subject: Subject, prefix: str) -> list[UUID]:
    return [UUID(p.removeprefix(prefix)) for p in subject.principals if p.startswith(prefix)]


def _access_list_grants(subject: Subject) -> ColumnElement[bool]:
    by_type = [
        and_(DocumentAcl.principal_type == kind, DocumentAcl.principal_id.in_(ids))
        for kind, prefix in (
            ("user", "user:"),
            ("group", "group:"),
            ("department", "dept:"),
            ("role", "role:"),
        )
        if (ids := _ids(subject, prefix))
    ]
    return (
        select(DocumentAcl.id)
        .where(
            DocumentAcl.document_id == Document.id,
            or_(DocumentAcl.principal_type == "tenant", *by_type),
        )
        .exists()
    )


def _policy_clauses(
    subject: Subject, rules: Rules, granted: ColumnElement[bool]
) -> list[ColumnElement[bool]]:
    clauses = [
        false() if t is None else not_(func.coalesce(compile_condition(t, subject), true()))
        for t in rules.deny
    ]
    allowed = [
        func.coalesce(compile_condition(t, subject), false()) for t in rules.allow if t is not None
    ]
    return [*clauses, or_(granted, *allowed)]


def document_filter(subject: Subject, rules: Rules) -> list[ColumnElement[bool]]:
    """WHERE clauses selecting the documents the subject may read."""
    granted = or_(Document.owner_id == subject.user_id, _access_list_grants(subject))
    return [
        Document.tenant_id == subject.tenant_id,
        Document.deleted_at.is_(None),
        Document.classification <= subject.clearance,
        *_policy_clauses(subject, rules, granted),
    ]


def retrieval_filter(subject: Subject, rules: Rules, as_of: date) -> list[ColumnElement[bool]]:
    """WHERE clauses for searching chunks joined to their documents."""
    granted = Chunk.acl_principals.overlap(_text_array(subject.principals))
    return [
        Chunk.tenant_id == subject.tenant_id,
        Chunk.document_id == Document.id,
        Chunk.is_active.is_(True),
        Chunk.classification <= subject.clearance,
        Document.deleted_at.is_(None),
        Document.classification <= subject.clearance,
        Document.status.in_(RETRIEVABLE),
        or_(Document.expiry_date.is_(None), Document.expiry_date >= as_of),
        *_policy_clauses(subject, rules, granted),
    ]


async def filter_documents(db: AsyncSession, subject: Subject, ids: Sequence[UUID]) -> set[UUID]:
    """Which of these documents the subject may read. Used for citations and tools."""
    rules = await load_rules(db)
    query = select(Document.id).where(Document.id.in_(ids), *document_filter(subject, rules))
    return set(await db.scalars(query))


async def can_access_document(db: AsyncSession, subject: Subject, document: Document) -> bool:
    rows = await db.execute(
        select(DocumentAcl.principal_type, DocumentAcl.principal_id).where(
            DocumentAcl.document_id == document.id
        )
    )
    principals = document_principals(document.owner_id, ((k, i) for k, i in rows))
    return is_readable(subject, document, principals, await load_rules(db))
