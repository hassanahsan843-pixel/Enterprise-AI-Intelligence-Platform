"""Attribute-based access rules: a small, closed expression language. No I/O, no eval.

    {"all": [...]}  {"any": [...]}  {"not": {...}}
    {"attr": "resource.classification", "op": "<=", "value": {"attr": "subject.clearance"}}
    {"attr": "resource.document_type", "op": "in", "value": ["payroll", "contract"]}
    {"attr": "resource.department_id", "op": "is_null"}

Logic is three-valued like SQL: comparing a missing value gives "unknown" (None).
An allow policy applies only when its condition is True. A deny policy applies unless
its condition is False, so missing data never widens access.
"""

import operator
from collections.abc import Callable, Mapping
from typing import Any
from uuid import UUID

RESOURCE_ATTRS = {
    "classification": "int",
    "department_id": "uuid",
    "owner_id": "uuid",
    "document_type": "str",
    "source": "str",
    "tags": "str_list",
}
SUBJECT_ATTRS = {
    "clearance": "int",
    "department_id": "uuid",
    "user_id": "uuid",
}
COMPARATORS: dict[str, Callable[[Any, Any], bool]] = {
    "==": operator.eq,
    "!=": operator.ne,
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
}
OPERATORS = {
    "int": {"==", "!=", "<", "<=", ">", ">=", "in", "is_null"},
    "uuid": {"==", "!=", "in", "is_null"},
    "str": {"==", "!=", "in", "is_null"},
    "str_list": {"intersects", "is_null"},
}
MAX_DEPTH = 6
MAX_ITEMS = 100


class InvalidPolicy(ValueError):
    pass


def _literal(value: Any, kind: str) -> Any:
    if kind == "int" and type(value) is int and -32768 <= value <= 32767:
        return value
    if kind in ("str", "str_list") and isinstance(value, str) and "\x00" not in value:
        return value
    if kind == "uuid" and isinstance(value, str | UUID):
        try:
            return value if isinstance(value, UUID) else UUID(value)
        except ValueError as exc:
            raise InvalidPolicy(f"not a UUID: {value}") from exc
    raise InvalidPolicy(f"value does not match attribute type {kind}")


def parse(node: Any, depth: int = 0) -> tuple[Any, ...]:
    """Validate a condition and return it as a tree of tuples."""
    if depth > MAX_DEPTH or not isinstance(node, dict):
        raise InvalidPolicy("condition must be an object nested at most 6 levels")
    keys = set(node)
    if keys in ({"all"}, {"any"}):
        key = next(iter(keys))
        items = node[key]
        if not isinstance(items, list) or not 0 < len(items) <= MAX_ITEMS:
            raise InvalidPolicy(f"{key} needs a non-empty list")
        return (key, [parse(item, depth + 1) for item in items])
    if keys == {"not"}:
        return ("not", parse(node["not"], depth + 1))
    if not ({"attr", "op"} <= keys <= {"attr", "op", "value"}):
        raise InvalidPolicy("unknown condition shape")

    scope, _, name = str(node["attr"]).partition(".")
    if scope != "resource" or name not in RESOURCE_ATTRS:
        raise InvalidPolicy(f"unknown resource attribute: {node['attr']}")
    kind, op = RESOURCE_ATTRS[name], node["op"]
    if op not in OPERATORS[kind]:
        raise InvalidPolicy(f"operator {op} is not allowed for {name}")
    if op == "is_null":
        return ("is_null", name)
    if "value" not in node:
        raise InvalidPolicy("value is required")
    value = node["value"]

    if isinstance(value, dict):
        ref_scope, _, ref = str(value.get("attr")).partition(".")
        if set(value) != {"attr"} or ref_scope != "subject" or SUBJECT_ATTRS.get(ref) != kind:
            raise InvalidPolicy("reference must be a subject attribute of the same type")
        if op not in COMPARATORS:
            raise InvalidPolicy(f"operator {op} needs a literal value")
        return ("cmp", name, op, ("subject", ref))
    if op in ("in", "intersects"):
        if not isinstance(value, list) or not 0 < len(value) <= MAX_ITEMS:
            raise InvalidPolicy(f"{op} needs a non-empty list")
        return (op, name, [_literal(v, kind) for v in value])
    return ("cmp", name, op, ("literal", _literal(value, kind)))


def evaluate(
    tree: tuple[Any, ...], resource: Mapping[str, Any], subject: Mapping[str, Any]
) -> bool | None:
    head = tree[0]
    if head in ("all", "any"):
        results = [evaluate(child, resource, subject) for child in tree[1]]
        decisive: bool = head == "any"
        if decisive in results:
            return decisive
        return None if None in results else not decisive
    if head == "not":
        inner = evaluate(tree[1], resource, subject)
        return None if inner is None else not inner
    actual = resource.get(tree[1])
    if head == "is_null":
        return actual is None
    if actual is None:
        return None
    if head == "in":
        return actual in tree[2]
    if head == "intersects":
        return bool(set(actual) & set(tree[2]))
    _, _, op, (source, operand) = tree
    expected = subject.get(operand) if source == "subject" else operand
    return None if expected is None else COMPARATORS[op](actual, expected)
