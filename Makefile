.PHONY: up down logs ps test lint typecheck fmt smoke migrate seed openapi e2e
TOOL = docker compose run --rm --build --no-deps

up:
	docker compose up -d --build --wait
down:
	docker compose down
logs:
	docker compose logs -f --tail=100
ps:
	docker compose ps
test:
	docker compose run --rm --build backend-tools python -m pytest -p no:cacheprovider
	$(TOOL) model-server-tools python -m pytest -p no:cacheprovider
lint:
	$(TOOL) backend-tools sh -c "python -m ruff check . && python -m ruff format --check ."
	$(TOOL) frontend-tools pnpm lint
typecheck:
	$(TOOL) backend-tools python -m mypy
	$(TOOL) frontend-tools pnpm typecheck
fmt:
	uvx ruff format backend services/model-server
	uvx ruff check --fix backend services/model-server
eval:
	docker compose run --rm --build -e EAP_EVAL=1 backend-tools python -m pytest -p no:cacheprovider -s tests/integration/test_retrieval_eval.py

# Browser tests with a scripted model. Puts the normal model settings back afterwards.
E2E = docker compose -f docker-compose.yml -f docker-compose.e2e.yml
e2e:
	E2E_TENANT=e2e-$$(date +%s) sh -c '$(E2E) up -d --build --wait && \
	  $(E2E) run --rm seed python -m app.cli.e2e_seed $$E2E_TENANT && \
	  $(E2E) run --rm --build e2e; status=$$?; \
	  $(E2E) stop fake-llm; docker compose up -d --wait; exit $$status'

smoke:
	docker compose exec -T backend-api python -m app.cli.smoke
migrate:
	docker compose run --rm --build migrate
seed:
	docker compose run --rm seed
openapi:
	$(TOOL) -v "$(CURDIR)/docs:/docs" backend-tools sh -c "python -m app.cli.export_openapi /docs/api/openapi.json && python -m app.cli.export_erd /docs/architecture/erd.md"
