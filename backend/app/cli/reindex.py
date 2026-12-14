"""Re-index documents whose chunks were made by an older chunker or have no vectors from the
current default embedding model, for example after changing the model or chunking rules.

Each stale document is reprocessed as a new version: the published version stays searchable
until the new one is ready, so search keeps working during the migration. Vectors cached
under the old model are not reused, because the embedding cache and the query cache are
keyed by model (and the query cache by model version).

Usage: python -m app.cli.reindex [--tenant SLUG] [--limit N] [--dry-run]
"""

import argparse
import asyncio
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.settings import DbAdminSettings
from app.models.identity import Tenant
from app.services.documents import queue_reindex, stale_documents


async def run(tenant: str | None, limit: int, dry_run: bool) -> dict[str, int]:
    engine = create_async_engine(DbAdminSettings().platform_database_url.get_secret_value())
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    queued: dict[str, int] = {}
    try:
        async with sessions() as db:
            query = select(Tenant.id, Tenant.slug).where(Tenant.status == "active")
            if tenant:
                query = query.where(Tenant.slug == tenant)
            tenants: list[tuple[uuid.UUID, str]] = [(r[0], r[1]) for r in await db.execute(query)]
        for tenant_id, slug in tenants:
            async with sessions() as db, db.begin():
                stale = await stale_documents(db, tenant_id, limit)
                if not dry_run:
                    for document in stale:
                        await queue_reindex(db, document)
                queued[slug] = len(stale)
    finally:
        await engine.dispose()
    return queued


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tenant")
    parser.add_argument("--limit", type=int, default=1000, help="documents per tenant per run")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    queued = asyncio.run(run(args.tenant, args.limit, args.dry_run))
    verb = "would queue" if args.dry_run else "queued"
    for slug, count in queued.items():
        print(f"{slug}: {verb} {count} documents")


if __name__ == "__main__":
    main()
