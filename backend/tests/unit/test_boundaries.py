"""Boundary value analysis of the request limits.

Each limit is tried just below, at, and just above its edge: the edge itself must be accepted
and one step past it refused, so an off-by-one in either direction fails here.
"""

import io
import uuid
from typing import Any

import pytest
from fastapi import HTTPException, UploadFile
from pydantic import BaseModel, ValidationError

from app.schemas.admin import DatasetCreate, EvalCaseIn, ModelWrite
from app.schemas.chat import ChatStreamRequest
from app.schemas.documents import AclEntry, AclUpdate, SearchRequest
from app.schemas.identity import (
    ForgotPasswordRequest,
    LoginRequest,
    MfaVerifyRequest,
    QuotaUpdate,
    ResetPasswordRequest,
    TenantWrite,
)
from app.services import documents

ID = str(uuid.uuid4())


def ok(model: type[BaseModel], **values: Any) -> BaseModel:
    return model.model_validate(values)


def refused(model: type[BaseModel], **values: Any) -> None:
    with pytest.raises(ValidationError):
        model.model_validate(values)


def chat(content: Any = "q", **more: Any) -> dict[str, Any]:
    return {"conversation_id": ID, "content": content, "client_message_id": "m"} | more


@pytest.mark.parametrize(
    ("length", "accepted"),
    [(0, False), (1, True), (2, True), (3999, True), (4000, True), (4001, False)],
)
def test_question_length(length: int, accepted: bool) -> None:
    body = chat("q" * length)
    (ok if accepted else refused)(ChatStreamRequest, **body)


def test_blank_questions_and_queries_are_refused_and_others_trimmed() -> None:
    for blank in (" ", "\n\t ", " " * 4000):
        refused(ChatStreamRequest, **chat(blank))
        refused(SearchRequest, query=blank)
        refused(EvalCaseIn, category="c", question=blank)
    request = ok(ChatStreamRequest, **chat("  how much leave?  "))
    assert isinstance(request, ChatStreamRequest) and request.content == "how much leave?"
    # Padding does not count towards the limit: 4000 characters plus spaces is still allowed.
    ok(ChatStreamRequest, **chat(" " + "q" * 4000 + " "))


@pytest.mark.parametrize(("count", "accepted"), [(0, True), (10, True), (11, False)])
def test_attachments_per_question(count: int, accepted: bool) -> None:
    body = chat(attachment_ids=[str(uuid.uuid4()) for _ in range(count)])
    (ok if accepted else refused)(ChatStreamRequest, **body)


@pytest.mark.parametrize(("length", "accepted"), [(0, False), (1, True), (64, True), (65, False)])
def test_client_message_id_length(length: int, accepted: bool) -> None:
    (ok if accepted else refused)(ChatStreamRequest, **chat(client_message_id="m" * length))


@pytest.mark.parametrize(
    ("length", "accepted"), [(0, False), (1, True), (2000, True), (2001, False)]
)
def test_search_query_length(length: int, accepted: bool) -> None:
    (ok if accepted else refused)(SearchRequest, query="q" * length)


@pytest.mark.parametrize(
    ("limit", "accepted"),
    [(0, False), (1, True), (20, True), (100, True), (101, False), (-1, False)],
)
def test_search_result_limit(limit: int, accepted: bool) -> None:
    (ok if accepted else refused)(SearchRequest, query="q", limit=limit)


@pytest.mark.parametrize(
    ("name", "accepted"),
    [("", False), ("   ", False), ("a", True), ("a" * 200, True), ("a" * 201, False)],
)
def test_names_are_trimmed_and_bounded(name: str, accepted: bool) -> None:
    (ok if accepted else refused)(ForgotPasswordRequest, tenant_slug=name, email="a@b.example")


@pytest.mark.parametrize(
    ("slug", "accepted"),
    [
        ("a", False),
        ("ab", True),
        ("a" * 40, True),
        ("a" * 41, False),
        ("Acme", False),
        ("acme_co", False),
        ("acme-co-2", True),
        ("acme\n", False),
    ],
)
def test_tenant_slug(slug: str, accepted: bool) -> None:
    (ok if accepted else refused)(TenantWrite, slug=slug, name="Acme")


@pytest.mark.parametrize(
    ("level", "accepted"), [(-1, False), (0, True), (1, True), (3, True), (4, False)]
)
def test_classification_levels(level: int, accepted: bool) -> None:
    from app.schemas.documents import DocumentUpdate

    (ok if accepted else refused)(DocumentUpdate, classification=level)


@pytest.mark.parametrize(("length", "accepted"), [(5, False), (6, True), (32, True), (33, False)])
def test_second_factor_code_length(length: int, accepted: bool) -> None:
    (ok if accepted else refused)(MfaVerifyRequest, code="1" * length)


@pytest.mark.parametrize(
    ("length", "accepted"), [(11, False), (12, True), (128, True), (129, False)]
)
def test_new_password_length(length: int, accepted: bool) -> None:
    (ok if accepted else refused)(ResetPasswordRequest, token="t", new_password="p" * length)  # noqa: S106


@pytest.mark.parametrize(("length", "accepted"), [(128, True), (129, False)])
def test_sign_in_password_is_capped_before_hashing(length: int, accepted: bool) -> None:
    # A megabyte password would make every hashing attempt expensive.
    body = {"tenant_slug": "acme", "email": "a@acme.example", "password": "p" * length}
    (ok if accepted else refused)(LoginRequest, **body)


@pytest.mark.parametrize(("length", "accepted"), [(256, True), (257, False)])
def test_reset_token_length(length: int, accepted: bool) -> None:
    (ok if accepted else refused)(ResetPasswordRequest, token="t" * length, new_password="p" * 12)


@pytest.mark.parametrize(("count", "accepted"), [(0, True), (500, True), (501, False)])
def test_acl_entries_per_document(count: int, accepted: bool) -> None:
    entries = [{"principal_type": "user", "principal_id": str(uuid.uuid4())}] * count
    (ok if accepted else refused)(AclUpdate, entries=entries)


def test_acl_entries_name_known_principals_only() -> None:
    refused(AclEntry, principal_type="everyone")
    refused(AclEntry, principal_type="user", permission="write")
    refused(AclEntry, principal_type="user", principal_id="not-a-uuid")


@pytest.mark.parametrize(
    ("count", "accepted"), [(0, False), (1, True), (2000, True), (2001, False)]
)
def test_cases_per_evaluation_dataset(count: int, accepted: bool) -> None:
    cases = [{"category": "c", "question": "q"}] * count
    (ok if accepted else refused)(DatasetCreate, name="d", version=1, cases=cases)


@pytest.mark.parametrize(("version", "accepted"), [(0, False), (1, True)])
def test_dataset_version_starts_at_one(version: int, accepted: bool) -> None:
    cases = [{"category": "c", "question": "q"}]
    (ok if accepted else refused)(DatasetCreate, name="d", version=version, cases=cases)


@pytest.mark.parametrize(
    ("value", "accepted"),
    [(-0.01, False), (0, True), (0.0001, True), (1e6, True), ("inf", False), ("nan", False)],
)
def test_money_values_are_finite_and_not_negative(value: Any, accepted: bool) -> None:
    model = {"purpose": "chat", "provider_id": ID, "model_name": "m", "version": "1"}
    (ok if accepted else refused)(ModelWrite, **model, cost_input_per_1k=value)
    (ok if accepted else refused)(QuotaUpdate, monthly_cost_limit_usd=value)


@pytest.mark.parametrize(("value", "accepted"), [(-1, False), (0, True), (10**9, True)])
def test_quota_counts_are_not_negative(value: int, accepted: bool) -> None:
    for field in ("monthly_token_limit", "max_users", "max_docs", "requests_per_minute"):
        (ok if accepted else refused)(QuotaUpdate, **{field: value})


@pytest.mark.parametrize(("dim", "accepted"), [(-1, False), (0, False), (1, True), (1024, True)])
def test_embedding_dimension_is_positive(dim: int, accepted: bool) -> None:
    model = {"purpose": "embedding", "provider_id": ID, "model_name": "m", "version": "1"}
    (ok if accepted else refused)(ModelWrite, **model, dim=dim)


def test_unknown_fields_are_refused_everywhere() -> None:
    refused(ChatStreamRequest, **chat(), is_admin=True)
    refused(SearchRequest, query="q", tenant_id=ID)
    refused(TenantWrite, slug="acme", name="Acme", owner="me")


# --- upload size ---------------------------------------------------------------------------


async def digest(size: int, limit: int) -> int:
    upload = UploadFile(io.BytesIO(b"x" * size), filename="f.txt")
    _, measured = await documents._digest(upload, limit)
    return measured


@pytest.mark.parametrize("limit", [1, 1024 * 1024 - 1, 1024 * 1024, 1024 * 1024 + 1])
async def test_upload_at_the_limit_passes_and_one_byte_more_does_not(limit: int) -> None:
    # Limits on both sides of the 1 MiB read size, so a chunking bug cannot hide.
    assert await digest(limit, limit) == limit
    assert await digest(limit - 1, limit) == limit - 1 if limit > 1 else True
    with pytest.raises(HTTPException) as caught:
        await digest(limit + 1, limit)
    assert caught.value.status_code == 413


async def test_an_empty_upload_is_refused() -> None:
    with pytest.raises(HTTPException) as caught:
        await digest(0, 10)
    assert caught.value.status_code == 422
