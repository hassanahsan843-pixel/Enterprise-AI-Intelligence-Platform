# Testing

| What | Where | Run |
|---|---|---|
| Unit and integration | `backend/tests/{unit,integration}` | `docker compose run --rm backend-tools python -m pytest` |
| Security (all routes) | `backend/tests/security` | part of the same run |
| Boundary values | `backend/tests/unit/test_boundaries.py` | part of the same run |
| Single sign-on (fake identity provider) | `backend/tests/integration/test_oidc.py` | part of the same run |
| Web components | `frontend/src/**/*.test.ts*` | `pnpm test` |
| Browser journeys and accessibility (axe, WCAG 2.2 AA, both themes) | `frontend/e2e` | `make e2e` or `./dev.ps1 e2e` |
| Retrieval and answer quality | `backend/tests/integration/test_*_eval.py` | see `docs/experiments` |
| Release gates | `evaluation/gates.{yaml,py}` | `python evaluation/gates.py` |
| Load, soak | `evaluation/load/loadtest.py` | see the file (`--soak` for a long run) |
| Chaos (dependency outages) | `evaluation/chaos/chaos.py` | `python evaluation/chaos/chaos.py --tenant load-a` |
| Backup and restore drill | `infrastructure/scripts/drill.py` | `python infrastructure/scripts/drill.py` |
| Document type classifier | `ml/training/doctype` | see `docs/ml` |
| API fuzzing | `evaluation/fuzz/fuzz_api.py` | see the file |

Last full run, 2026-12-22: backend 741 passed, 3 skipped, coverage 91.6% (lines and branches,
floor 85%); web components 50 passed (gate 95.7%); browser 10 passed, with no axe violations on
login, chat, search, documents, workspace and settings in either theme. The test audit, with
its findings, boundary values and acceptance matrix, is [audit-2026-12.md](audit-2026-12.md).

## Load test results (development machine, 12 cores, whole stack in Docker, 2026-12-13)

Tenant `load-a`: 100 accounts (`python -m app.cli.load_seed`), 30 documents published through
the real pipeline (bge-m3 embeddings, ClamAV, parser). Each simulated user signs in as its own
account and mixes searches, lists, `/users/me` and, for a small share, real answers from
`llama3.2:3b` on CPU. Think time 0.5–1.5 s. Figures in ms.

| Run | Requests/s | Errors | search p50 / p95 | `/me` p50 / p95 | answer p50 / p95 |
|---|---|---|---|---|---|
| 25 users, 120 s, 1 API process, before the fix below | 4.0 | 0 | 5,253 / 8,148 | 1,473 / – | ~20,000 |
| 25 users, 120 s, 1 API process | 9.8 | 0 | 227 / 1,006 | 41 / 345 | 7,935 / 13,175 |
| 100 users, 120 s, 1 API process | 13.9 | 0 | 6,769 / 13,688 | 1,670 / 5,530 | 16,752 / 26,555 |
| 100 users, 120 s, 4 API processes (`API_WORKERS=4`) | 26.5 | 0 | 371 / 2,159 | 90 / 658 | 71,925 / 102,688 |

**Found and fixed:** duplicate removal and source selection compared 1,024-dimension vectors in
a Python loop on the event loop (~175 and ~170–330 ms per search), which stalled every other
request in the process. `math.sumprod` with each vector's length computed once, and MMR that
updates each candidate's overlap only against the newest choice, brought both under 15 ms.
`Server-Timing` on search responses now shows each stage.

Reading the 100-user rows: one API process saturates at ~14 requests/s; four processes double
the throughput and bring search back under 400 ms at the median. Answers get slower with more
processes because the one local CPU model is shared by more concurrent questions; every answer
still completed. No request was refused (429/503) in any run.

**Soak:** 25 users for 30 minutes, 4 API processes, 1% of users asking for answers: 21,218
requests, **0 errors**, none refused. p50/p95: search 96/289 ms, `/me` 16/83 ms, answers
3.9/7.2 s. p95 of the non-answer requests per 3-minute window stayed between 180 and 281 ms;
last quarter against first quarter: 1.25× (gate: 1.5×). Memory at the end: API 882 MiB (four
processes), model server 2.5 GiB, Postgres 250 MiB. Memory was sampled only at the end, so
the run shows no latency drift but does not prove there is no slow leak.

## Chaos results (2026-12-13)

`evaluation/chaos/chaos.py` pauses one container at a time with `docker compose pause` and
checks what users see, then that the system recovers after `unpause`. 10 of 10 checks pass:

| Paused | While down | After |
|---|---|---|
| model server | search answers 200 with `degraded: ["vector"]` (keyword search) in ~10 s (query embedding timeout) | vector search used again |
| parser | upload accepted, document waits in `extracting` | published |
| ingestion worker | upload accepted, queued | published |
| RabbitMQ | upload accepted, event kept in the outbox | published |
| Redis | 503 with `Retry-After` after 2 s | requests work |

**Found and fixed:** with Redis paused, requests hung for 30 s and then failed with 500: the
one Redis client used the 30 s read timeout needed for blocking stream reads. Answer streams
now have their own client; everything else times out after 2 s, and an unreachable Redis or
an open circuit breaker answers 503 instead of 500. The first run also showed the
model-server check passing for the wrong reason (a cached query vector); the check now uses a
new query every time.

## Backup and restore drill (2026-12-13)

`infrastructure/scripts/drill.py` dumps the database (`pg_dump -Fc`), copies every object of
the four buckets with a SHA-256 manifest (`python -m app.cli.backup_objects`), restores the
dump into a **new** database beside the live one, and checks it. Result: **PASS**.

- Row counts of all reference tables equal the live ones (16 tenants, 166 users, 54 documents,
  114 chunks, 4,759 audit entries, ...).
- Row-level security came back: 55 tables with forced RLS, 93 policies (live: 93).
- All 14,312 object copies match their manifest; every version of the 53 live documents has
  its original in the backup with the SHA-256 recorded at upload.
- Time: database dump 2.2 MB and restore 3 s; object copy 338 s (14,312 small files written to
  a Windows-mounted folder: file creation, not transfer, dominates).

**Found and fixed:** the `seed` tools container replaced the shared settings instead of
extending them, so it had no storage address; the first verification counted a deleted
document whose files are purged by design.

Not covered: restoring objects back into a storage server, point-in-time recovery (WAL
archiving is not configured) and off-site copies. The drill shows the backup is complete and
consistent, on this data size only.

## Fuzzing result (2026-12-13)

8,338 requests from two throwaway accounts over every route in the OpenAPI file: odd path ids
(NUL, bidi controls, SQL, 300-character values), boundary limits and cursors, and bodies with
empty, huge, wrongly typed and script values. Run against a separate API instance with the
per-user rate limit lifted.

The first run found server errors for a NUL in the path (fixed). After the fixes the only 5xx
answers were the endpoints that were then still `501 Not implemented` (all of them are
implemented now); no response leaked a stack trace or SQL, and every error was problem+json.

## Exploratory findings fixed

Driving the real stack (Ollama model) found that any answer slower than 5 s to start failed:
redis-py 8 added a 5 s read timeout. The scripted model in the integration and browser tests
answers instantly, so they could not catch it; a unit test now guards the setting.

## Gaps against the plan

All of this ran on one development machine, not on production hardware or a cluster, and
network faults were simulated by pausing containers, not by dropping packets or adding delay.
There is no user-feedback-to-evaluation loop. The evaluation sets (83 hand-written cases and
the generated 1,000-question set) were written by the developer and not independently
reviewed.
