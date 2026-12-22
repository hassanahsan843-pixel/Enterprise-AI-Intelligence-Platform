"""The outbox relay: every committed event reaches the queue at least once, a broker outage
loses nothing, and one malformed event cannot hold up the ones behind it."""

# ruff: noqa: F811  (pytest fixtures are imported and then named as parameters)

import uuid
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.resources import Resources
from app.models.platform import OutboxEvent
from app.workers import default, ingestion, relay
from tests.integration.conftest import Roles
from tests.integration.test_auth_api import Company, app, company, settings  # noqa: F401
from tests.integration.test_ingestion_pipeline import res  # noqa: F401


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, tuple[Any, ...]]]:
    """Every message the relay hands to the broker, by actor."""
    found: list[tuple[str, tuple[Any, ...]]] = []
    actors = [*ingestion.STAGE_ACTORS.values(), ingestion.default_stage]
    actors += [ingestion.purge_document, default.run_workflow]
    for actor in actors:
        monkeypatch.setattr(
            actor, "send", lambda *args, name=actor.actor_name: found.append((name, args))
        )
    return found


async def add(roles: Roles, company: Company, *events: tuple[str, Any]) -> list[uuid.UUID]:
    async with async_sessionmaker(roles.platform, expire_on_commit=False)() as db, db.begin():
        rows = [
            OutboxEvent(
                tenant_id=company.tenant_id,
                aggregate_type="test",
                aggregate_id=uuid.uuid4(),
                event_type=kind,
                payload=payload,
            )
            for kind, payload in events
        ]
        db.add_all(rows)
    return [row.id for row in rows]


async def published(roles: Roles, ids: list[uuid.UUID]) -> list[bool]:
    async with async_sessionmaker(roles.platform)() as db:
        rows = await db.execute(
            select(OutboxEvent.id, OutboxEvent.published_at).where(OutboxEvent.id.in_(ids))
        )
        found = {row.id: row.published_at is not None for row in rows}
    return [found[i] for i in ids]


async def drain_all(res: Resources) -> None:
    while await relay.relay_once(res):
        pass


async def test_each_event_goes_to_its_worker_with_the_request_id(
    res: Resources, roles: Roles, company: Company, sent: list[tuple[str, tuple[Any, ...]]]
) -> None:
    version, document, run = (str(uuid.uuid4()) for _ in range(3))
    ids = await add(
        roles,
        company,
        ("ingest.stage", {"stage": "extract", "version_id": version, "request_id": "r1"}),
        ("ingest.stage", {"stage": "chunk", "version_id": version}),
        ("document.delete", {"document_id": document}),
        ("workflow.run", {"run_id": run, "request_id": "r3"}),
    )
    await drain_all(res)
    tenant = str(company.tenant_id)
    mine = [(name, args) for name, args in sent if args[0] == tenant]
    assert mine == [
        (ingestion.STAGE_ACTORS["extract"].actor_name, (tenant, version, "extract", "r1")),
        (ingestion.default_stage.actor_name, (tenant, version, "chunk", None)),
        (ingestion.purge_document.actor_name, (tenant, document, None)),
        (default.run_workflow.actor_name, (tenant, run, "r3")),
    ]
    assert await published(roles, ids) == [True] * 4


async def test_a_malformed_event_is_set_aside_and_the_rest_still_flow(
    res: Resources, roles: Roles, company: Company, sent: list[tuple[str, tuple[Any, ...]]]
) -> None:
    good = str(uuid.uuid4())
    ids = await add(
        roles,
        company,
        ("ingest.stage", {"version_id": good}),  # no stage
        ("document.delete", {"document_id": 42}),  # not a string id
        ("workflow.run", {}),
        ("something.else", {"x": 1}),  # unknown kinds are logged, not retried forever
        ("document.delete", {"document_id": good}),
    )
    await drain_all(res)
    tenant = str(company.tenant_id)
    assert [args for _, args in sent if args[0] == tenant] == [(tenant, good, None)]
    assert await published(roles, ids) == [True] * 5


async def test_a_broker_outage_loses_nothing(
    res: Resources,
    roles: Roles,
    company: Company,
    monkeypatch: pytest.MonkeyPatch,
    sent: list[tuple[str, tuple[Any, ...]]],  # no other event reaches a real broker
) -> None:
    def down(*_: Any) -> None:
        raise ConnectionError("broker unreachable")

    monkeypatch.setattr(ingestion.purge_document, "send", down)
    ids = await add(roles, company, ("document.delete", {"document_id": str(uuid.uuid4())}))
    with pytest.raises(ConnectionError):
        await drain_all(res)
    assert await published(roles, ids) == [False]  # rolled back, to be sent again
    calls: list[Any] = []
    monkeypatch.setattr(ingestion.purge_document, "send", lambda *a: calls.append(a))
    await drain_all(res)
    assert await published(roles, ids) == [True]
    assert any(call[0] == str(company.tenant_id) for call in calls)
