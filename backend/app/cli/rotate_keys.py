"""Re-encrypt every stored MFA secret with the current key (EAP_MFA_KEY_ID).

Rotation: add the new key to EAP_MFA_KEYS beside the old one, set EAP_MFA_KEY_ID to it,
deploy, run this, then remove the old key. Rows already on the current key are left alone,
so it can be run again safely. CSRF keys need no data change: put the new key first in
EAP_CSRF_KEYS and drop the old one after the longest session lifetime.

Usage: python -m app.cli.rotate_keys [--dry-run]
"""

import argparse
import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.db.settings import DbAdminSettings
from app.models.identity import UserMfa
from app.security.keys import keyring


async def rotate(dry_run: bool) -> tuple[int, int]:
    ring = keyring(get_settings())
    # MFA rows of every tenant: this is a platform operation.
    engine = create_async_engine(DbAdminSettings().platform_database_url.get_secret_value())
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    changed = total = 0
    try:
        async with sessions() as db, db.begin():
            rows = await db.scalars(
                select(UserMfa).where(UserMfa.totp_secret_enc.is_not(None)).with_for_update()
            )
            for factor in rows:
                total += 1
                stored = factor.totp_secret_enc
                if stored is None or not ring.needs_rotation(stored):
                    continue
                changed += 1
                if not dry_run:
                    factor.totp_secret_enc = ring.encrypt(ring.decrypt(stored))
            if dry_run:
                await db.rollback()
    finally:
        await engine.dispose()
    return changed, total


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    changed, total = asyncio.run(rotate(args.dry_run))
    verb = "would re-encrypt" if args.dry_run else "re-encrypted"
    print(f"{verb} {changed} of {total} MFA secrets")


if __name__ == "__main__":
    main()
