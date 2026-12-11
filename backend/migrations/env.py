import asyncio
import re
from logging.config import fileConfig
from typing import Any

from alembic import context
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from app.db.settings import DbAdminSettings
from app.models import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# Objects created by hand-written migrations, invisible to the models.
_UNMANAGED = re.compile(r"^(audit_logs|usage_records)_(default|y\d{4}m\d{2})")
_MANUAL_NAMES = {"fk_documents_current_version", "ix_conversations_title_fts"}


def include_object(obj: Any, name: str | None, type_: str, reflected: bool, other: Any) -> bool:
    if not name:
        return True
    return not (name in _MANUAL_NAMES or (type_ == "table" and _UNMANAGED.match(name)))


def run(connection: Connection) -> None:
    context.configure(
        connection=connection, target_metadata=Base.metadata, include_object=include_object
    )
    with context.begin_transaction():
        context.run_migrations()


async def main() -> None:
    url = (
        config.attributes.get("url") or DbAdminSettings().migration_database_url.get_secret_value()
    )
    engine = create_async_engine(url)
    async with engine.connect() as connection:
        await connection.run_sync(run)
        await connection.commit()
    await engine.dispose()


asyncio.run(main())
