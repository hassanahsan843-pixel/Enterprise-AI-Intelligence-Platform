"""Retrieval through the real database: permissions, deletion, time and the search API."""

# ruff: noqa: F811  (pytest fixtures are imported and then named as parameters)

import uuid
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from app.ai.retrieval import engine
from app.ai.retrieval.types import Config, Filters
from app.core.context import Subject
from app.core.resources import Resources
from app.domain.principals import subject_principals
from tests import files
from tests.integration.test_auth_api import Browser, Company
from tests.integration.test_ingestion_pipeline import (  # noqa: F401  (fixtures)
    admin,
    app,
    company,
    drain,
    employee,
    other,
    res,
    upload,
)

LOW = Config(strategy="keyword")


def subject(company: Company, name: str, clearance: int) -> Subject:
    user = company.users[name].id
    return Subject(company.tenant_id, user, clearance, None, subject_principals(user, None, [], []))


async def publish(
    browser: Browser, res: Resources, monkeypatch: pytest.MonkeyPatch, path: Path, **fields: Any
) -> uuid.UUID:
    response = await upload(browser, path, **fields)
    assert response.status_code == 202, response.text
    await drain(res, monkeypatch)
    return uuid.UUID(response.json()["id"])


@pytest.mark.parametrize("strategy", ["vector", "keyword", "hybrid"])
async def test_what_you_cannot_read_is_never_a_candidate(
    strategy: str,
    tmp_path: Path,
    admin: Browser,
    res: Resources,
    company: Company,
    other: Company,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_id = await publish(
        admin, res, monkeypatch, files.text(tmp_path / "a.txt", "Parking rules."), acl="tenant"
    )
    # The best match for the query, but only its owner may read it.
    secret = await publish(
        admin, res, monkeypatch, files.text(tmp_path / "b.txt", "Salary bands salary bands.")
    )
    config = Config(strategy=strategy)  # type: ignore[arg-type]
    asked = "salary bands parking"
    mine = await engine.retrieve(res, subject(company, "admin", 2), asked, config=config)
    assert secret in {c.document_id for c in mine.candidates}
    theirs = await engine.retrieve(res, subject(company, "employee", 1), asked, config=config)
    assert {c.document_id for c in theirs.candidates} <= {open_id}
    assert all(s.candidate.document_id == open_id for s in theirs.selected)
    stranger = await engine.retrieve(res, subject(other, "platform", 3), asked, config=config)
    assert stranger.candidates == [] and not stranger.sufficient_evidence
    # A filter cannot widen access.
    forced = await engine.retrieve(
        res,
        subject(company, "employee", 1),
        asked,
        Filters(document_ids=(secret,)),
        config,
    )
    assert forced.candidates == []


async def test_deleted_expired_and_future_documents(
    tmp_path: Path,
    admin: Browser,
    res: Resources,
    company: Company,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def add(name: str, body: str, **fields: Any) -> uuid.UUID:
        path = files.text(tmp_path / name, body)
        return await publish(admin, res, monkeypatch, path, **fields)

    old = await add(
        "old.txt", "Leave is 22 days.", effective_date="2025-01-01", expiry_date="2025-12-31"
    )
    new = await add("new.txt", "Leave is 25 days.", effective_date="2026-01-01")
    who = subject(company, "admin", 2)

    async def found(as_of: date) -> set[uuid.UUID]:
        result = await engine.retrieve(res, who, "leave days", config=LOW, as_of=as_of)
        return {c.document_id for c in result.candidates}

    assert await found(date(2026, 6, 1)) == {new}
    assert await found(date(2025, 6, 1)) == {old}
    assert (await admin.delete(f"/api/v1/documents/{new}")).status_code == 202
    assert await found(date(2026, 6, 1)) == set()  # before any worker has run


async def test_exact_codes_and_reranker_failure(
    tmp_path: Path,
    admin: Browser,
    res: Resources,
    company: Company,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = await publish(
        admin, res, monkeypatch, files.text(tmp_path / "p.txt", "Rule POL-2026-14 applies.")
    )
    await publish(
        admin, res, monkeypatch, files.text(tmp_path / "q.txt", "Rule POL-2026-15 applies.")
    )
    who = subject(company, "admin", 2)

    class Broken:
        async def scores(self, query: str, passages: Any) -> list[float]:
            raise TimeoutError

    result = await engine.retrieve(res, who, "pol-2026-14", reranker=Broken())
    assert result.rerank_degraded and result.sufficient_evidence
    assert result.candidates[0].document_id == target

    class Reversed:
        async def scores(self, query: str, passages: Any) -> list[float]:
            return [0.9 if "15" in p else 0.0 for p in passages]

    result = await engine.retrieve(res, who, "pol-2026-14", reranker=Reversed())
    # Even a reranker that prefers the look-alike cannot push the exact code down.
    assert "POL-2026-14" in result.selected[0].content


async def test_search_api(
    tmp_path: Path,
    admin: Browser,
    employee: Browser,
    res: Resources,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await publish(admin, res, monkeypatch, files.txt(tmp_path / "h.txt"), title="Handbook")
    body = {"query": "annual leave manager", "limit": 1}
    nothing = (await employee.post("/api/v1/search", json=body)).json()
    assert nothing["items"] == [] and not any(nothing["facets"].values())
    response = await admin.post("/api/v1/search", json=body)
    assert response.status_code == 200, response.text
    hit = response.json()["items"][0]
    assert hit["title"] == "Handbook" and "⟦" in hit["snippet"]
    assert response.json()["facets"]["year"]
    assert (await admin.post("/api/v1/search", json={"query": ""})).status_code == 422
    bad = {"query": "x", "cursor": "-1"}
    assert (await admin.post("/api/v1/search", json=bad)).status_code == 422


async def test_filters_narrow_by_type_department_and_date(
    tmp_path: Path,
    admin: Browser,
    res: Resources,
    company: Company,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy = await publish(
        admin,
        res,
        monkeypatch,
        files.text(tmp_path / "p.txt", "Travel allowance is 40 euros a day."),
        document_type="policy",
        effective_date="2024-03-01",
    )
    memo = await publish(
        admin,
        res,
        monkeypatch,
        files.text(tmp_path / "m.txt", "Travel allowance rises to 45 euros a day."),
        document_type="memo",
        effective_date="2026-02-01",
    )
    who = subject(company, "admin", 2)

    async def found(filters: Filters) -> set[uuid.UUID]:
        result = await engine.retrieve(res, who, "travel allowance euros", filters, LOW)
        return {c.document_id for c in result.candidates}

    assert await found(Filters()) == {policy, memo}
    assert await found(Filters(document_types=("memo",))) == {memo}
    assert await found(Filters(date_from=date(2025, 1, 1))) == {memo}
    assert await found(Filters(date_to=date(2025, 1, 1))) == {policy}
    assert await found(Filters(department_ids=(uuid.uuid4(),))) == set()
    assert await found(Filters(department_ids=(company.department_id,))) <= {policy, memo}
