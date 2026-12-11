"""The Python rule and both SQL predicates must make the same decision for every document.

Each example creates random policies, documents and a caller, inside a transaction that is
rolled back. Set EAP_PROPERTY_EXAMPLES to run more examples.
"""

import asyncio
import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from app.core.context import Subject
from app.domain import policy
from app.domain.principals import document_principals, subject_principals
from app.models.documents import Chunk, Document, DocumentAcl, DocumentVersion
from app.models.identity import Department, Group, Tenant, User
from app.services import permissions
from tests.integration.conftest import Database

EXAMPLES = int(os.environ.get("EAP_PROPERTY_EXAMPLES", "300"))
TODAY = date(2026, 6, 15)


@dataclass
class World:
    loop: asyncio.AbstractEventLoop
    engine: AsyncEngine
    tenant: uuid.UUID
    departments: list[uuid.UUID]
    users: list[uuid.UUID]
    groups: list[uuid.UUID]
    roles: list[uuid.UUID]


@pytest.fixture(scope="module")
def world(database: Database) -> Iterator[World]:
    loop = asyncio.new_event_loop()
    engine = create_async_engine(database.platform)
    tenant = uuid.uuid4()
    departments = [uuid.uuid4() for _ in range(3)]
    users = [uuid.uuid4() for _ in range(3)]
    groups = [uuid.uuid4() for _ in range(3)]

    async def setup() -> None:
        async with AsyncSession(engine) as db, db.begin():
            db.add(Tenant(id=tenant, slug=f"p-{tenant.hex[:8]}", name="property"))
            await db.flush()
            for index, identifier in enumerate(departments):
                db.add(
                    Department(id=identifier, tenant_id=tenant, name=str(index), code=str(index))
                )
            for index, identifier in enumerate(users):
                db.add(
                    User(
                        id=identifier,
                        tenant_id=tenant,
                        email=f"{index}@{tenant.hex}.example",
                        display_name=str(index),
                    )
                )
            for index, identifier in enumerate(groups):
                db.add(Group(id=identifier, tenant_id=tenant, name=str(index)))

    loop.run_until_complete(setup())
    yield World(loop, engine, tenant, departments, users, groups, [uuid.uuid4(), uuid.uuid4()])
    loop.run_until_complete(engine.dispose())
    loop.close()


# Indices into the world's pools keep the strategies independent of the database.
pick3 = st.integers(0, 2)
maybe3 = st.none() | pick3
types = st.sampled_from(["policy", "contract", "payroll"])

documents = st.fixed_dictionaries(
    {
        "owner": pick3,
        "department": maybe3,
        "classification": st.integers(0, 3),
        "document_type": st.none() | types,
        "source": st.sampled_from(["upload", "api"]),
        "tags": st.lists(st.sampled_from(["a", "b", "c"]), max_size=2, unique=True),
        "status": st.sampled_from(["published", "published", "updating", "failed", "uploaded"]),
        "active": st.sampled_from([True, True, True, False]),
        "expiry": st.none() | st.sampled_from([-1, 0, 1]),
        "deleted": st.sampled_from([False, False, False, True]),
        "acl": st.lists(
            st.tuples(st.sampled_from(["user", "group", "department", "role", "tenant"]), pick3),
            max_size=3,
            unique=True,
        ),
    }
)

leaves = st.one_of(
    st.fixed_dictionaries(
        {
            "attr": st.just("resource.classification"),
            "op": st.sampled_from(["==", "!=", "<", "<=", ">", ">="]),
            "value": st.integers(0, 3) | st.just({"attr": "subject.clearance"}),
        }
    ),
    st.fixed_dictionaries(
        {
            "attr": st.just("resource.document_type"),
            "op": st.sampled_from(["==", "!="]),
            "value": types,
        }
    ),
    st.fixed_dictionaries(
        {
            "attr": st.just("resource.document_type"),
            "op": st.just("in"),
            "value": st.lists(types, min_size=1, max_size=2),
        }
    ),
    st.fixed_dictionaries(
        {
            "attr": st.just("resource.department_id"),
            "op": st.sampled_from(["==", "!="]),
            "value": st.just({"attr": "subject.department_id"}),
        }
    ),
    st.fixed_dictionaries(
        {
            "attr": st.just("resource.owner_id"),
            "op": st.sampled_from(["==", "!="]),
            "value": st.just({"attr": "subject.user_id"}),
        }
    ),
    st.fixed_dictionaries(
        {
            "attr": st.sampled_from(["resource.department_id", "resource.document_type"]),
            "op": st.just("is_null"),
        }
    ),
    st.fixed_dictionaries(
        {
            "attr": st.just("resource.tags"),
            "op": st.just("intersects"),
            "value": st.lists(st.sampled_from(["a", "b"]), min_size=1, max_size=2),
        }
    ),
)
conditions: st.SearchStrategy[dict[str, Any]] = st.recursive(
    leaves,
    lambda inner: st.one_of(
        st.fixed_dictionaries({"all": st.lists(inner, min_size=1, max_size=3)}),
        st.fixed_dictionaries({"any": st.lists(inner, min_size=1, max_size=3)}),
        st.fixed_dictionaries({"not": inner}),
    ),
    max_leaves=5,
)
policies = st.lists(st.tuples(st.sampled_from(["allow", "deny"]), conditions), max_size=3)
callers = st.fixed_dictionaries(
    {
        "user": pick3,
        "clearance": st.integers(0, 3),
        "department": maybe3,
        "groups": st.sets(pick3, max_size=2),
        "roles": st.sets(st.integers(0, 1), max_size=2),
    }
)


async def _compare(
    world: World, caller: dict[str, Any], docs: list[dict[str, Any]], rules: permissions.Rules
) -> None:
    pools = {
        "user": world.users,
        "group": world.groups,
        "department": world.departments,
        "role": world.roles * 2,
        "tenant": [None] * 3,
    }
    department = caller["department"]
    user = world.users[caller["user"]]
    subject = Subject(
        tenant_id=world.tenant,
        user_id=user,
        clearance=caller["clearance"],
        department_id=None if department is None else world.departments[department],
        principals=subject_principals(
            user,
            None if department is None else world.departments[department],
            [world.groups[i] for i in caller["groups"]],
            [world.roles[i] for i in caller["roles"]],
        ),
    )
    async with AsyncSession(world.engine) as db, db.begin() as transaction:
        expected_documents, expected_chunks = set(), set()
        for number, spec in enumerate(docs):
            entries = [(kind, pools[kind][index]) for kind, index in spec["acl"]]
            expiry = None if spec["expiry"] is None else TODAY + timedelta(days=spec["expiry"])
            document = Document(
                id=uuid.uuid4(),
                tenant_id=world.tenant,
                display_id=f"{uuid.uuid4().hex}",
                title="t",
                owner_id=world.users[spec["owner"]],
                department_id=None
                if spec["department"] is None
                else world.departments[spec["department"]],
                classification=spec["classification"],
                document_type=spec["document_type"],
                source=spec["source"],
                tags=spec["tags"],
                status=spec["status"],
                expiry_date=expiry,
                deleted_at=datetime.now(UTC) if spec["deleted"] else None,
            )
            db.add(document)
            await db.flush()
            for kind, identifier in set(entries):
                db.add(
                    DocumentAcl(
                        tenant_id=world.tenant,
                        document_id=document.id,
                        principal_type=kind,
                        principal_id=identifier,
                    )
                )
            version = DocumentVersion(
                tenant_id=world.tenant,
                document_id=document.id,
                version_no=1,
                sha256="0" * 64,
                mime_type="text/plain",
                size_bytes=1,
                storage_key=str(number),
                uploaded_by=document.owner_id,
            )
            db.add(version)
            await db.flush()
            principals = document_principals(document.owner_id, entries)
            db.add(
                Chunk(
                    tenant_id=world.tenant,
                    document_id=document.id,
                    document_version_id=version.id,
                    ordinal=0,
                    content="c",
                    content_hash="h",
                    token_count=1,
                    is_active=spec["active"],
                    classification=spec["classification"],
                    acl_principals=principals,
                )
            )
            await db.flush()
            if permissions.is_readable(subject, document, principals, rules):
                expected_documents.add(document.id)
                searchable = spec["status"] in ("published", "updating") and spec["active"]
                if searchable and (expiry is None or expiry >= TODAY):
                    expected_chunks.add(document.id)

        listed = await db.scalars(
            select(Document.id).where(*permissions.document_filter(subject, rules))
        )
        assert set(listed) == expected_documents, "document_filter"
        retrieved = await db.scalars(
            select(Chunk.document_id).where(*permissions.retrieval_filter(subject, rules, TODAY))
        )
        assert set(retrieved) == expected_chunks, "retrieval_filter"
        await transaction.rollback()


@settings(max_examples=EXAMPLES, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(caller=callers, docs=st.lists(documents, min_size=1, max_size=6), raw=policies)
def test_python_and_sql_agree(
    world: World,
    caller: dict[str, Any],
    docs: list[dict[str, Any]],
    raw: list[tuple[str, dict[str, Any]]],
) -> None:
    for _, condition in raw:
        policy.parse(condition)  # the strategy must only produce valid conditions
    world.loop.run_until_complete(_compare(world, caller, docs, permissions.parse_rules(raw)))


def test_database_is_reachable(world: World) -> None:
    async def ping() -> None:
        async with world.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    world.loop.run_until_complete(ping())
