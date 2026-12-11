"""A small concurrent load test of the read paths, against a running stack with demo data.

    python loadtest.py --base http://localhost:8000 --users 10 --seconds 30

The password of the demo users comes from EAP_SEED_PASSWORD. Accounts that must still set
up MFA (the demo admin) are refused, so they are not used. Rate-limited responses (429)
are counted separately: they show the limits working, not a failure.
"""

import argparse
import asyncio
import os
import random
import statistics
import time
from collections import defaultdict

import httpx

ACCOUNTS = ("hr.manager", "hr.employee", "finance.analyst", "engineer", "knowledge")
QUERIES = ("annual leave", "expense limit", "remote work", "security incident", "travel policy")


async def user(
    args: argparse.Namespace, index: int, until: float, found: dict[str, list[tuple[int, float]]]
) -> None:
    async with httpx.AsyncClient(base_url=args.base, timeout=60) as client:
        accounts = args.accounts.split(",")
        mailbox = accounts[index % len(accounts)]
        response = await client.post(
            "/api/v1/auth/login",
            json={
                "tenant_slug": args.tenant,
                "email": f"{mailbox}@{args.tenant}.example",
                "password": os.environ["EAP_SEED_PASSWORD"],
            },
        )
        response.raise_for_status()
        headers = {"X-CSRF-Token": client.cookies.get("eap_csrf", "")}
        while time.monotonic() < until:
            name = random.choice(("search", "search", "documents", "conversations", "me"))
            start = time.perf_counter()
            if name == "search":
                body = {"query": random.choice(QUERIES)}
                response = await client.post("/api/v1/search", json=body, headers=headers)
            else:
                path = {
                    "documents": "/api/v1/documents",
                    "conversations": "/api/v1/chat/conversations",
                    "me": "/api/v1/users/me",
                }[name]
                response = await client.get(path)
            found[name].append((response.status_code, (time.perf_counter() - start) * 1000))
            await asyncio.sleep(random.uniform(0.2, 1.0))


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://localhost:8000")
    parser.add_argument("--tenant", default="acme")
    parser.add_argument("--accounts", default=",".join(ACCOUNTS), help="demo mailboxes")
    parser.add_argument("--users", type=int, default=6)
    parser.add_argument("--seconds", type=int, default=30)
    args = parser.parse_args()
    found: dict[str, list[tuple[int, float]]] = defaultdict(list)
    until = time.monotonic() + args.seconds
    await asyncio.gather(*(user(args, i, until, found) for i in range(args.users)))
    errors = 0
    print(f"{args.users} users for {args.seconds} s")
    print("request        count  429  errors  p50 ms  p95 ms")
    for name, results in sorted(found.items()):
        limited = sum(s == 429 for s, _ in results)
        failed = sum(s >= 400 and s != 429 for s, _ in results)
        errors += failed
        times = sorted(t for s, t in results if s < 400) or [0.0]
        p95 = times[min(len(times) - 1, int(len(times) * 0.95))]
        print(
            f"{name:14}{len(results):6}{limited:5}{failed:8}"
            f"{statistics.median(times):8.0f}{p95:8.0f}"
        )
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
