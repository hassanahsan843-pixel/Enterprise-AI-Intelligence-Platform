"""Backup and restore drill for the compose stack. Run from the repository root:

    python infrastructure/scripts/drill.py [--keep]

1. Dumps the database (pg_dump, one consistent snapshot) and copies every object bucket.
2. Restores the dump into a NEW database beside the live one (never over it).
3. Checks the restore: row counts of reference tables equal the live ones, append-only
   tables have no more rows than live, row-level security is still forced on the tenant
   tables, and every document version in the RESTORED database has its original in the
   object backup with the recorded SHA-256.
4. Reports how long backup and restore took (the recovery time this data size needs) and
   drops the scratch database unless --keep is given.

Backups land in backups/drill-<time>/ (ignored by git). Uses `docker compose`, so the stack
must be running.
"""

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Reference data: should not change while the drill runs.
STABLE = ("tenants", "users", "roles", "role_permissions", "departments", "access_policies",
          "documents", "document_versions", "chunks")  # fmt: skip
# Written continuously by a running system: the snapshot can only be behind.
GROWING = ("audit_logs", "messages", "usage_records")


def run(*args: str, stdin: bytes | None = None, capture: bool = True) -> str:
    done = subprocess.run(args, input=stdin, capture_output=capture, check=False, cwd=ROOT)
    if done.returncode:
        sys.stderr.write(done.stderr.decode(errors="replace") if done.stderr else "")
        raise SystemExit(f"failed: {' '.join(args[:6])}")
    return done.stdout.decode(errors="replace") if done.stdout else ""


def psql(database: str, query: str) -> str:
    return run(
        "docker", "compose", "exec", "-T", "postgres", "sh", "-c",
        f'psql -U "$POSTGRES_USER" -d {database} -At -c "{query}"',
    ).strip()  # fmt: skip


def live_database() -> str:
    return run("docker", "compose", "exec", "-T", "postgres", "sh", "-c", 'echo "$POSTGRES_DB"').strip()


def count(database: str, table: str) -> int:
    return int(psql(database, f"SELECT count(*) FROM {table}"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", action="store_true", help="keep the restored database")
    args = parser.parse_args()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    folder = ROOT / "backups" / f"drill-{stamp}"
    folder.mkdir(parents=True)
    live, scratch = live_database(), f"drill_{stamp.replace('-', '_')}"
    failures: list[str] = []

    started = time.monotonic()
    dump = folder / "database.dump"
    dump.write_bytes(
        subprocess.run(
            ["docker", "compose", "exec", "-T", "postgres", "sh", "-c",
             'pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB"'],
            capture_output=True, check=True, cwd=ROOT,
        ).stdout
    )  # fmt: skip
    live_counts = {t: count(live, t) for t in STABLE + GROWING}
    env = {**os.environ, "MSYS_NO_PATHCONV": "1"}
    copied = subprocess.run(
        ["docker", "compose", "run", "--rm", "-v", f"{folder}:/backup", "seed",
         "python", "-m", "app.cli.backup_objects", "backup", "/backup/objects"],
        check=False, cwd=ROOT, env=env, capture_output=True,
    )  # fmt: skip
    if copied.returncode:
        sys.stderr.write(copied.stderr.decode(errors="replace")[-2000:])
        raise SystemExit("object backup failed")
    print(" ", copied.stdout.decode(errors="replace").strip().splitlines()[-1])
    backed_up = time.monotonic() - started
    print(f"backup: {dump.stat().st_size / 1e6:.1f} MB database + objects in {backed_up:.0f} s")

    started = time.monotonic()
    run("docker", "compose", "exec", "-T", "postgres", "sh", "-c", f'createdb -U "$POSTGRES_USER" {scratch}')
    run(
        "docker", "compose", "exec", "-T", "postgres", "sh", "-c",
        f'pg_restore --exit-on-error -U "$POSTGRES_USER" -d {scratch}', stdin=dump.read_bytes(),
    )  # fmt: skip
    restored = time.monotonic() - started
    print(f"restore into {scratch}: {restored:.0f} s")

    try:
        for table in STABLE:
            got = count(scratch, table)
            ok = got == live_counts[table]
            print(f"  {table:18} live {live_counts[table]:7}  restored {got:7}  {'ok' if ok else 'DIFFERS'}")
            if not ok:
                failures.append(f"{table} row count differs")
        for table in GROWING:
            got = count(scratch, table)
            ok = 0 < got <= live_counts[table] or live_counts[table] == 0
            print(f"  {table:18} live {live_counts[table]:7}  restored {got:7}  {'ok' if ok else 'WRONG'}")
            if not ok:
                failures.append(f"{table} restored more rows than existed")
        forced = psql(scratch, "SELECT count(*) FROM pg_class WHERE relforcerowsecurity")
        policies = psql(scratch, "SELECT count(*) FROM pg_policies")
        live_policies = psql(live, "SELECT count(*) FROM pg_policies")
        print(f"  row-level security: {forced} tables forced, {policies} policies (live {live_policies})")
        if policies != live_policies or forced == "0":
            failures.append("row-level security not restored")
        verify = subprocess.run(
            ["docker", "compose", "run", "--rm", "-v", f"{folder}:/backup", "seed", "python", "-m",
             "app.cli.backup_objects", "verify", "/backup/objects", "--database", scratch],
            capture_output=True, cwd=ROOT, env=env, check=False,
        )  # fmt: skip
        lines = [line for line in verify.stdout.decode().splitlines() if line.strip()]
        print("  objects:", lines[-1] if lines else verify.stderr.decode()[-300:])
        if verify.returncode:
            failures.append("object backup does not match the restored database")
    finally:
        if not args.keep:
            run("docker", "compose", "exec", "-T", "postgres", "sh", "-c", f'dropdb -U "$POSTGRES_USER" {scratch}')

    print(f"\nrecovery time for this data: backup {backed_up:.0f} s + restore {restored:.0f} s")
    print("PASS" if not failures else "FAIL: " + "; ".join(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
