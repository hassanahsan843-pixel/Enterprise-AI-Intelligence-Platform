"""The remaining branches of the permission code, one by one."""

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import deps
from app.domain import policy, principals


def test_null_checks_need_no_value_and_other_operators_need_one() -> None:
    tree = policy.parse({"attr": "resource.department_id", "op": "is_null"})
    assert tree == ("is_null", "department_id")
    assert policy.evaluate(tree, {"department_id": None}, {}) is True
    assert policy.evaluate(tree, {"department_id": uuid.uuid4()}, {}) is False
    with pytest.raises(policy.InvalidPolicy, match="value is required"):
        policy.parse({"attr": "resource.classification", "op": "<="})


def test_subject_references_only_with_comparisons() -> None:
    with pytest.raises(policy.InvalidPolicy, match="literal value"):
        policy.parse(
            {"attr": "resource.classification", "op": "in", "value": {"attr": "subject.clearance"}}
        )


def test_a_principal_other_than_everyone_needs_an_id() -> None:
    assert principals.principal("tenant", None) == principals.EVERYONE
    with pytest.raises(ValueError, match="needs an id"):
        principals.principal("group", None)


def test_unknown_routes_have_no_permission() -> None:
    with pytest.raises(LookupError):
        deps.permission_for("GET", "/no-such-route")


def test_handlers_refuse_requests_without_a_signed_in_user() -> None:
    request = SimpleNamespace(state=SimpleNamespace())
    with pytest.raises(HTTPException) as refused:
        deps.current(request)  # type: ignore[arg-type]
    assert refused.value.status_code == 401
