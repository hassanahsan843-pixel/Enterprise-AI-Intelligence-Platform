"""Chaos experiments on the local compose stack: take one dependency away at a time and check
that the platform degrades the way it is designed to, then recovers.

    python evaluation/chaos/chaos.py --tenant load-a

Run it from the repository root on the machine running the stack (it calls `docker compose`).
Each dependency is paused with `docker compose pause` and always unpaused afterwards, so
nothing is deleted or restarted. Expectations:

| Taken away     | Expected while it is gone                                      |
|----------------|----------------------------------------------------------------|
| model-server   | search still answers, from keywords, and says `degraded`       |
| parser         | uploads are accepted and finish once the parser is back        |
| worker-ingestion | uploads queue; they are processed after the worker returns   |
| redis          | requests get 503 + Retry-After within seconds, then recover   |
| rabbitmq       | uploads are accepted (outbox); published once it is back       |

Needs EAP_SEED_PASSWORD and a load tenant (`python -m app.cli.load_seed load-a`).
"""

import argparse
import contextlib
import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator

import httpx

BASE = "http://127.0.0.1:8000"


def compose(*args: str) -> None:
    subprocess.run(["docker", "compose", *args], check=True, capture_output=True)


@contextlib.contextmanager
def paused(service: str) -> Iterator[None]:
    compose("pause", service)
    try:
        yield
    finally:
        compose("unpause", service)


class Session:
    def __init__(self, tenant: str, mailbox: str) -> None:
        self.client = httpx.Client(base_url=BASE, timeout=30)
        response = self.client.post(
            "/api/v1/auth/login",
            json={
                "tenant_slug": tenant,
                "email": f"{mailbox}@{tenant}.example",
                "password": os.environ["EAP_SEED_PASSWORD"],
            },
        )
        response.raise_for_status()
        self.headers = {"X-CSRF-Token": self.client.cookies.get("eap_csrf", "")}

    def search(self, query: str = "annual leave") -> httpx.Response:
        return self.client.post("/api/v1/search", json={"query": query}, headers=self.headers)

    def upload(self, name: str) -> str:
        body = f"# Chaos {name}\n\nChaos drill document {name} {time.time()}.\n"
        response = self.client.post(
            "/api/v1/documents",
            headers=self.headers,
            data={"title": f"Chaos {name}", "acl": "tenant"},
            files={"file": (f"chaos-{name}-{time.time_ns()}.md", body.encode(), "text/markdown")},
        )
        response.raise_for_status()
        return str(response.json()["id"])

    def status(self, document: str) -> str:
        return str(self.client.get(f"/api/v1/documents/{document}/status").json()["status"])


def wait(check: Callable[[], bool], seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        with contextlib.suppress(httpx.HTTPError):
            if check():
                return True
        time.sleep(2)
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--recovery-seconds", type=float, default=300)
    args = parser.parse_args()
    session = Session(args.tenant, "knowledge")
    results: list[tuple[str, bool, str]] = []

    def record(name: str, ok: bool, detail: str) -> None:
        results.append((name, ok, detail))
        print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}", flush=True)

    # 1. Embedding service gone: search keeps answering from keywords.
    with paused("model-server"):
        started = time.monotonic()
        # A query never asked before: a cached query vector would not need the model server.
        response = session.search(f"annual leave carry over {time.time_ns()}")
        took = time.monotonic() - started
        body = response.json() if response.status_code == 200 else {}
        record(
            "model-server down: search",
            response.status_code == 200 and "vector" in body.get("degraded", []) and took < 25,
            f"status {response.status_code}, degraded {body.get('degraded')}, {took:.1f} s",
        )
    recovered = wait(lambda: session.search().json().get("degraded") == [], args.recovery_seconds)
    record("model-server back: full search", recovered, "vector search used again")

    # 2. Parser gone: an upload is accepted and published after the parser returns.
    with paused("parser"):
        document = session.upload("parser")
        time.sleep(15)
        during = session.status(document)
        record("parser down: upload accepted", during not in ("failed", "rejected"), f"status {during}")
    done = wait(lambda: session.status(document) == "published", args.recovery_seconds)
    record("parser back: document published", done, f"status {session.status(document)}")

    # 3. Ingestion worker gone: work waits in the queue.
    with paused("worker-ingestion"):
        document = session.upload("worker")
        time.sleep(5)
        record("worker down: upload accepted", session.status(document) != "failed", "queued")
    done = wait(lambda: session.status(document) == "published", args.recovery_seconds)
    record("worker back: document published", done, f"status {session.status(document)}")

    # 4. Message broker gone: the outbox holds the work until it is back.
    with paused("rabbitmq"):
        document = session.upload("broker")
        record("rabbitmq down: upload accepted", True, "stored and written to the outbox")
        time.sleep(5)
    done = wait(lambda: session.status(document) == "published", args.recovery_seconds)
    record("rabbitmq back: document published", done, f"status {session.status(document)}")

    # 5. Redis gone (sessions' rate limits, answer streams): fail fast, then recover.
    with paused("redis"):
        started = time.monotonic()
        try:
            code = session.search().status_code
        except httpx.HTTPError as exc:
            code = type(exc).__name__  # type: ignore[assignment]
        took = time.monotonic() - started
        record("redis down: 503 fast", took < 10 and code == 503, f"answer {code} after {took:.1f} s")
    recovered = wait(lambda: session.search().status_code == 200, args.recovery_seconds)
    record("redis back: search works", recovered, "")

    failed = [name for name, ok, _ in results if not ok]
    print(f"\n{len(results) - len(failed)} of {len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
