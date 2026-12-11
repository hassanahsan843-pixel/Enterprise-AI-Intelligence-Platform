# Enterprise AI Intelligence Platform

Permission-aware, citation-backed answers from company knowledge.

**Status:** a working local build, not production-ready. Phases 0–5 are built and tested;
phases 6–10 are partly done; the model training of phase 11 is not. Read
[limitations](docs/limitations.md) before relying on it.

See the [implementation plan](docs/implementation-plan/README.md), the
[demo script](docs/demo.md), [testing](docs/testing/README.md),
[threat model](docs/security/threat-model.md) and [deployment](docs/deployment/README.md).

| Measured on the evaluation set (83 questions) | Result |
|---|---|
| Retrieval recall@5 / MRR | 1.00 / 0.98 |
| Declines when it should / answers when it should | 100% / 89% |
| Unreadable documents retrieved or cited | 0 |

## Requirements

Docker Desktop. Everything builds, runs and is tested inside containers.

## Quick start

```powershell
docker compose up -d --build --wait
```

```powershell
docker compose exec -T backend-api python -m app.cli.smoke
```

Demo data (3 companies; password `SEED_PASSWORD` from `.env.example`):

```powershell
docker compose run --rm seed
```

Sign in at <http://localhost:3000/login> with company `acme` and, for example,
`hr.employee@acme.example`. Administrators (`admin@`, `platform@`) are asked to set up an
authenticator app. Reset emails land in Mailpit at <http://localhost:8025>.

Upload documents on the Documents page as `knowledge@acme.example`. See
[ingestion](docs/architecture/ingestion.md).

Search them on the Search page. `make eval` measures search quality; see
[experiments](docs/experiments/retrieval.md).

To try single sign-on, also start Keycloak:

```powershell
docker compose --profile sso up -d --wait
```

The first run pulls several GB of images; the first `smoke` also downloads the
`BAAI/bge-m3` embedding model (about 2.3 GB) into a Docker volume.

| Service | URL |
|---|---|
| Web app | http://localhost:3000 |
| API docs | http://localhost:8000/docs |
| RabbitMQ UI | http://localhost:15672 |
| Mailpit (dev email) | http://localhost:8025 |

To change ports or credentials, copy `.env.example` to `.env`.

## Chat model

Answers come from [Ollama](https://ollama.com) on the host by default:

```powershell
ollama pull llama3.2:3b
```

To use a cloud provider, set `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` in `.env` and add a model
with `POST /api/v1/admin/models`. See [answer generation](docs/architecture/generation.md).

## Tasks

Shortcuts for `up`, `down`, `logs`, `ps`, `test`, `lint`, `typecheck`, `fmt`, `smoke`,
`migrate`, `seed`, `openapi`:
`make <task>`, or `.\dev.ps1 <task>` if your PowerShell execution policy allows local scripts.

## Windows note

If Windows Application Control blocks compiled Python or Node libraries on the host
("An Application Control policy has blocked this file"), use the tasks above. They run
inside containers, so the policy does not need to change.
