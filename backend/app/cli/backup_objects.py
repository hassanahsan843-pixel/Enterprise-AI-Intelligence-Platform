"""Back up the object store and check it against the database.

    python -m app.cli.backup_objects backup <dir>            # every bucket, with a manifest
    python -m app.cli.backup_objects verify <dir> [--database <name>]

`backup` copies every object of the platform's buckets into <dir>/<bucket>/<key> and writes
<dir>/manifest.json (key, size, sha256). `verify` checks each copy against the manifest and
every version of a document that is not deleted, in the database (by default the live one;
a restored copy with --database): its original (or, if it was rejected, its quarantined
copy) must be in the backup with the SHA-256 recorded at upload. It runs with the
platform's database role and is for operators, not tenants.
"""

import argparse
import asyncio
import hashlib
import json
import sys
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings
from app.core.resources import Resources
from app.db.settings import DbAdminSettings


def _safe(root: Path, key: str) -> Path:
    target = (root / key).resolve()
    if not target.is_relative_to(root.resolve()):
        raise SystemExit(f"refusing an object key outside the backup folder: {key!r}")
    return target


async def backup(folder: Path) -> int:
    settings = get_settings()
    res = Resources(settings)
    manifest: dict[str, dict[str, dict[str, object]]] = {}
    try:
        async with res.s3() as client:
            slots = asyncio.Semaphore(16)  # copies in flight

            async def copy(bucket: str, key: str) -> None:
                async with slots:
                    body = await (await client.get_object(Bucket=bucket, Key=key))["Body"].read()
                path = _safe(folder / bucket, key)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
                manifest[bucket][key] = {
                    "size": len(body),
                    "sha256": hashlib.sha256(body).hexdigest(),
                }

            for bucket in settings.buckets:
                manifest[bucket] = {}
                pages = client.get_paginator("list_objects_v2").paginate(Bucket=bucket)
                async for page in pages:
                    await asyncio.gather(
                        *(copy(bucket, entry["Key"]) for entry in page.get("Contents", []))
                    )
    finally:
        await res.close()
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    total = sum(len(v) for v in manifest.values())
    print(f"backed up {total} objects from {len(manifest)} buckets")
    return 0


async def verify(folder: Path, database: str | None) -> int:
    settings = get_settings()
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    problems = 0
    for bucket, objects in manifest.items():
        for key, meta in objects.items():
            data = _safe(folder / bucket, key).read_bytes()
            if hashlib.sha256(data).hexdigest() != meta["sha256"]:
                problems += 1
                print(f"corrupt copy: {bucket}/{key}")
    url = make_url(DbAdminSettings().platform_database_url.get_secret_value())
    if database:
        url = url.set(database=database)
    engine = create_async_engine(url)
    async with engine.connect() as db:
        # Deleted documents have their files purged on purpose (services/documents.py).
        rows = (
            await db.execute(
                text(
                    "SELECT v.storage_key, v.sha256 FROM document_versions v"
                    " JOIN documents d ON d.id = v.document_id WHERE d.deleted_at IS NULL"
                )
            )
        ).all()
    await engine.dispose()
    # Rejected uploads are moved to quarantine with the same key.
    originals = {
        **manifest.get(settings.bucket_quarantine, {}),
        **manifest.get(settings.bucket_originals, {}),
    }
    missing = [key for key, _ in rows if key not in originals]
    wrong = [key for key, digest in rows if key in originals and originals[key]["sha256"] != digest]
    for key in missing[:10]:
        print(f"missing original: {key}")
    for key in wrong[:10]:
        print(f"checksum differs from the database: {key}")
    problems += len(missing) + len(wrong)
    print(f"{len(rows)} document versions checked against the backup, {problems} problems")
    return 1 if problems else 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("backup", "verify"))
    parser.add_argument("folder", type=Path)
    parser.add_argument("--database")
    args = parser.parse_args()
    if args.action == "backup":
        args.folder.mkdir(parents=True, exist_ok=True)
        return asyncio.run(backup(args.folder))
    return asyncio.run(verify(args.folder, args.database))


if __name__ == "__main__":
    sys.exit(main())
