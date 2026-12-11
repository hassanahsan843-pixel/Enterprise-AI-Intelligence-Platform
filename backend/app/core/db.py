"""Tenant-scoped database sessions."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

_SET = text("SELECT set_config(:name, :value, true)")


@asynccontextmanager
async def tenant_session(
    sessions: async_sessionmaker[AsyncSession],
    tenant_id: uuid.UUID,
    user_id: uuid.UUID | None = None,
) -> AsyncIterator[AsyncSession]:
    """One transaction with the tenant bound for row-level security.

    The setting is transaction-local, so it cannot leak to the next user of a pooled
    connection. Do not commit inside the block: that would drop the tenant binding.
    """
    async with sessions() as session, session.begin():
        await session.execute(_SET, {"name": "app.tenant_id", "value": str(tenant_id)})
        if user_id is not None:
            await session.execute(_SET, {"name": "app.user_id", "value": str(user_id)})
        yield session
