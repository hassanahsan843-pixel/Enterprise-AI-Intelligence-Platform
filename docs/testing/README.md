# Testing

| What | Where | Run |
|---|---|---|
| Unit and integration | `backend/tests/{unit,integration}` | `docker compose run --rm backend-tools python -m pytest` |
| Security (all routes) | `backend/tests/security` | part of the same run |
| Web components | `frontend/src/**/*.test.ts*` | `pnpm test` |
| Browser journeys | `frontend/e2e` | `make e2e` or `./dev.ps1 e2e` |
| Retrieval and answer quality | `backend/tests/integration/test_*_eval.py` | see `docs/experiments` |
| Release gates | `evaluation/gates.{yaml,py}` | `python evaluation/gates.py` |
| Load (read paths) | `evaluation/load/loadtest.py` | see the file |

## Load test result (development laptop, 2026-12-11)

Four users on a throwaway tenant for 60 s: 384 requests, no errors, none rate limited.
p95: sign-in lookups 18 ms, lists under 20 ms, search 66 ms.

That tenant has **no documents**, so these numbers show overhead, not search speed on real
data, and say nothing about capacity or answer generation. With the demo tenant's quota of 60
requests a minute most requests are refused with 429, which is the limit working.

## Gaps against the plan

No k6, stress or soak tests; no chaos tests; no user-feedback-to-evaluation loop; datasets are
one golden set of 83 cases, written by the developer and not independently reviewed.
