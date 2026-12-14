"""Load and soak tests against a running stack.

Set up a throwaway tenant with one account per virtual user, then run, for example from the
tools container on the stack's network:

    python -m app.cli.load_seed load-a --users 100
    python /evaluation/load/loadtest.py --tenant load-a --users 25 --seconds 120 --upload 30
    python /evaluation/load/loadtest.py --tenant load-a --users 100 --seconds 120
    python /evaluation/load/loadtest.py --tenant load-a --users 25 --seconds 1800 --soak

`--upload N` first publishes N documents from the large evaluation corpus through the real
pipeline (virus scan, parser, embeddings), so searches have something to find. A share of
virtual users' actions (`--chat`) ask a question and read the streamed answer.

Results per action: count, 429 (a rate limit working), 503 (load shedding working), errors,
and p50/p95/p99 of successful calls. `--soak` also reports each window of the run, and fails
when the error rate or p95 latency of the last windows drifts up against the first ones,
which is how leaks and slow build-ups show. The exit code is 1 when a gate fails.
The password of the load users comes from EAP_SEED_PASSWORD.
"""

import argparse
import asyncio
import json
import os
import random
import statistics
import time
from collections import defaultdict
from pathlib import Path

import httpx

QUERIES = (
    "annual leave", "expense limit", "remote work", "security incident", "travel policy",
    "carry over leave days", "notice period", "parental leave", "laptop replacement",
)  # fmt: skip
QUESTIONS = ("How many days of annual leave do employees get?", "What is the travel policy?")
CORPUS = Path(__file__).resolve().parents[1] / "datasets" / "corpus_large.jsonl"

Result = tuple[float, str, int, float]  # (when, action, status, milliseconds)


async def sign_in(client: httpx.AsyncClient, tenant: str, mailbox: str) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/login",
        json={
            "tenant_slug": tenant,
            "email": f"{mailbox}@{tenant}.example",
            "password": os.environ["EAP_SEED_PASSWORD"],
        },
    )
    response.raise_for_status()
    return {"X-CSRF-Token": client.cookies.get("eap_csrf", "")}


async def upload(args: argparse.Namespace) -> None:
    """Publish documents through the whole pipeline and wait until they are searchable."""
    rows = [json.loads(line) for line in CORPUS.read_text(encoding="utf-8").splitlines()]
    rows = [r for r in rows if "everyone" in r["acl"]][: args.upload]
    async with httpx.AsyncClient(base_url=args.base, timeout=120) as client:
        headers = await sign_in(client, args.tenant, "knowledge")
        ids = []
        for row in rows:
            response = await client.post(
                "/api/v1/documents",
                headers=headers,
                data={"title": row["title"], "classification": "1", "acl": "tenant"},
                files={"file": (f"{row['key']}.md", row["body"].encode(), "text/markdown")},
            )
            if response.status_code == 409:  # already uploaded by an earlier run
                continue
            response.raise_for_status()
            ids.append(response.json()["id"])
        started = time.monotonic()
        waiting = set(ids)
        while waiting and time.monotonic() - started < 1800:
            for document in list(waiting):
                status = (await client.get(f"/api/v1/documents/{document}/status")).json()
                if status.get("status") in ("published", "failed", "rejected"):
                    waiting.discard(document)
            await asyncio.sleep(2)
        print(f"published {len(ids) - len(waiting)} of {len(ids)} documents "
              f"in {time.monotonic() - started:.0f} s")  # fmt: skip


async def ask(client: httpx.AsyncClient, headers: dict[str, str]) -> int:
    made = await client.post("/api/v1/chat/conversations", json={}, headers=headers)
    if made.status_code != 201:
        return made.status_code
    body = {
        "conversation_id": made.json()["id"],
        "content": random.choice(QUESTIONS),
        "client_message_id": os.urandom(8).hex(),
    }
    async with client.stream("POST", "/api/v1/chat/stream", json=body, headers=headers) as reply:
        if reply.status_code != 200:
            return reply.status_code
        async for line in reply.aiter_lines():
            if line.startswith("event: answer_complete") or line.startswith("event: error"):
                break
    return 200


async def user(args: argparse.Namespace, index: int, until: float, found: list[Result]) -> None:
    # Spread the sign-ins out, as people arrive over time rather than all at once.
    await asyncio.sleep(random.uniform(0, min(10.0, args.seconds / 10)))
    async with httpx.AsyncClient(base_url=args.base, timeout=180) as client:
        headers = await sign_in(client, args.tenant, f"user{index % args.accounts:03}")
        while time.monotonic() < until:
            roll = random.random()
            name = "chat" if roll < args.chat else random.choice(
                ("search", "search", "search", "documents", "conversations", "me")
            )
            start = time.perf_counter()
            try:
                if name == "chat":
                    status = await ask(client, headers)
                elif name == "search":
                    body = {"query": random.choice(QUERIES)}
                    status = (await client.post("/api/v1/search", json=body, headers=headers)).status_code
                else:
                    path = {"documents": "/api/v1/documents", "me": "/api/v1/users/me",
                            "conversations": "/api/v1/chat/conversations"}[name]  # fmt: skip
                    status = (await client.get(path)).status_code
            except httpx.HTTPError:
                status = 599  # timeout or broken connection
            found.append((time.monotonic(), name, status, (time.perf_counter() - start) * 1000))
            await asyncio.sleep(random.uniform(args.think / 2, args.think * 1.5))


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values) or [0.0]
    return ordered[min(len(ordered) - 1, int(len(ordered) * share))]


def table(results: list[Result]) -> tuple[int, int]:
    by_action: dict[str, list[Result]] = defaultdict(list)
    for result in results:
        by_action[result[1]].append(result)
    print("action          count   429   503  errors   p50 ms   p95 ms   p99 ms")
    errors = total = 0
    for name, rows in sorted(by_action.items()):
        ok = [ms for _, _, status, ms in rows if status < 400]
        failed = sum(status >= 400 and status not in (429, 503) for _, _, status, _ in rows)
        errors += failed
        total += len(rows)
        print(
            f"{name:14}{len(rows):7}{sum(r[2] == 429 for r in rows):6}"
            f"{sum(r[2] == 503 for r in rows):6}{failed:8}"
            f"{statistics.median(ok or [0.0]):9.0f}{percentile(ok, 0.95):9.0f}"
            f"{percentile(ok, 0.99):9.0f}"
        )
    return errors, total


def soak_report(results: list[Result], started: float, windows: int) -> bool:
    """Per-window error rate and p95; False when the end of the run is clearly worse."""
    span = (max(r[0] for r in results) - started) / windows
    rows = []
    print("\nwindow  requests  errors  p95 ms (non-chat)")
    for index in range(windows):
        part = [r for r in results if started + index * span <= r[0] < started + (index + 1) * span]
        errors = sum(r[2] >= 400 and r[2] not in (429, 503) for r in part)
        p95 = percentile([r[3] for r in part if r[2] < 400 and r[1] != "chat"], 0.95)
        rows.append((len(part), errors, p95))
        print(f"{index + 1:6}{len(part):10}{errors:8}{p95:9.0f}")
    head, tail = rows[: max(1, windows // 4)], rows[-max(1, windows // 4) :]
    head_p95 = statistics.mean(r[2] for r in head) or 1.0
    tail_p95 = statistics.mean(r[2] for r in tail)
    tail_errors = sum(r[1] for r in tail) / max(1, sum(r[0] for r in tail))
    drift = tail_p95 / head_p95
    print(f"p95 drift (last quarter / first quarter): {drift:.2f}x; "
          f"last quarter error rate {tail_errors:.2%}")  # fmt: skip
    return drift <= 2.0 and tail_errors <= 0.01


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://backend-api:8000")
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--users", type=int, default=25)
    parser.add_argument("--accounts", type=int, default=100, help="accounts the seed made")
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--think", type=float, default=2.0, help="mean pause between actions")
    parser.add_argument("--chat", type=float, default=0.03, help="share of actions that chat")
    parser.add_argument("--upload", type=int, default=0)
    parser.add_argument("--soak", action="store_true")
    parser.add_argument("--max-error-rate", type=float, default=0.01)
    args = parser.parse_args()
    if args.upload:
        await upload(args)
    found: list[Result] = []
    started = time.monotonic()
    until = started + args.seconds
    await asyncio.gather(*(user(args, i, until, found) for i in range(args.users)))
    print(f"\n{args.users} users for {args.seconds} s, {len(found) / args.seconds:.1f} requests/s")
    errors, total = table(found)
    passed = errors <= args.max_error_rate * max(1, total)
    if args.soak and found:
        passed = soak_report(found, started, windows=10) and passed
    print("PASS" if passed else "FAIL")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
