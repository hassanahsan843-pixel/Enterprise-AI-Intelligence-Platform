"""Token counts from the model's tokenizer, re-indexing after a chunker or model change, and
access policies taking effect on search."""

# ruff: noqa: F811  (pytest fixtures are imported and then named as parameters)

import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.ai.retrieval import engine
from app.ai.retrieval.types import Config
from app.core.resources import Resources
from app.ingestion import services
from app.ingestion.chunking import DEFAULT_CHUNKER, count_tokens
from app.models.documents import DocumentVersion
from app.services.documents import queue_reindex, stale_documents
from tests import files
from tests.integration.conftest import Roles
from tests.integration.test_auth_api import Browser, Company
from tests.integration.test_ingestion_pipeline import (  # noqa: F401  (fixtures)
    admin,
    app,
    chunks,
    company,
    drain,
    employee,
    res,
    upload,
)
from tests.integration.test_retrieval import subject

LONG = " ".join(f"Rule {n}: claims of {n * 37} euros need form {n}-B." for n in range(1, 120))


class Strict:
    """A tokenizer that counts three times what the chunker estimates."""

    async def count(self, texts: list[str]) -> list[int]:
        return [3 * count_tokens(t) for t in texts]


async def test_chunks_fit_the_models_own_token_count(
    tmp_path: Path,
    admin: Browser,
    res: Resources,
    company: Company,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(services, "tokenizer_for", lambda *_: Strict())
    accepted = (await upload(admin, files.text(tmp_path / "long.txt", LONG))).json()
    await drain(res, monkeypatch)
    stored = await chunks(res, company, accepted["id"])
    limit = res.settings.chunk_max_tokens
    assert stored and all(c.token_count <= limit for c in stored)
    assert all(c.token_count == 3 * count_tokens(c.content) for c in stored)
    # Nothing was lost in the second split.
    text = " ".join(c.content for c in stored)
    assert "Rule 1:" in text and "Rule 119:" in text


async def test_reindex_moves_stale_documents_to_the_current_chunker(
    tmp_path: Path,
    admin: Browser,
    res: Resources,
    company: Company,
    roles: Roles,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    accepted = (await upload(admin, files.text(tmp_path / "a.txt", "Parking is free."))).json()
    await drain(res, monkeypatch)
    sessions = async_sessionmaker(roles.platform, expire_on_commit=False)
    async with sessions() as db, db.begin():
        assert await stale_documents(db, company.tenant_id, 10) == []
        # As if the chunking rules had changed since this document was indexed.
        await db.execute(
            update(DocumentVersion)
            .where(DocumentVersion.document_id == uuid.UUID(accepted["id"]))
            .values(chunker_version="structure-0")
        )
    async with sessions() as db, db.begin():
        stale = await stale_documents(db, company.tenant_id, 10)
        assert [str(d.id) for d in stale] == [accepted["id"]]
        await queue_reindex(db, stale[0])
    # Until the new version is published, the old chunks still answer.
    assert await chunks(res, company, accepted["id"])
    async with sessions() as db, db.begin():
        assert await stale_documents(db, company.tenant_id, 10) == []  # already queued
    await drain(res, monkeypatch)
    async with sessions() as db:
        assert await stale_documents(db, company.tenant_id, 10) == []
    versions = (await admin.get(f"/api/v1/documents/{accepted['id']}/versions")).json()
    assert [v["version_no"] for v in versions] == [2, 1]
    live = await chunks(res, company, accepted["id"])
    assert {c.document_version_id for c in live} == {uuid.UUID(versions[0]["id"])}
    assert DEFAULT_CHUNKER.version  # the version the new chunks were made with


async def test_an_access_policy_takes_effect_on_search(
    tmp_path: Path,
    admin: Browser,
    res: Resources,
    company: Company,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    accepted = (
        await upload(
            admin,
            files.text(tmp_path / "p.txt", "Bonus payments are made in March."),
            acl="tenant",
            classification="1",
        )
    ).json()
    await drain(res, monkeypatch)
    who = subject(company, "employee", 1)

    async def found() -> set[str]:
        result = await engine.retrieve(
            res, who, "bonus payments March", config=Config(strategy="keyword")
        )
        return {str(c.document_id) for c in result.candidates}

    assert accepted["id"] in await found()
    deny: dict[str, Any] = {
        "name": "no internal for employees",
        "effect": "deny",
        "resource_type": "document",
        "condition": {"attr": "resource.classification", "op": ">=", "value": 1},
    }
    created = await admin.post("/api/v1/admin/policies", json=deny)
    assert created.status_code == 201, created.text
    assert accepted["id"] not in await found()
    policy = f"/api/v1/admin/policies/{created.json()['id']}"
    assert (await admin.patch(policy, json=deny | {"enabled": False})).status_code == 200
    assert accepted["id"] in await found()
    assert (await admin.delete(policy)).status_code == 204
