# Developer entrypoints. Run `make help` for the list.
SHELL := /bin/bash
COMPOSE := docker compose -f infra/compose/docker-compose.yml --env-file .env
# Export .env into a recipe's environment (native processes: API dev, AI service, web).
WITH_ENV := set -a && source ./.env && set +a &&
OLLAMA_MODELS := qwen3:4b qwen3:8b qwen3-embedding:0.6b qwen3-vl:4b

.DEFAULT_GOAL := help
.PHONY: help setup env infra up down reset ps logs migrate api ai ai-api ai-worker web models obs \
        contracts test test-integration lint typecheck check spike-queue upload parse

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

env: ## Create .env from .env.example if missing
	@test -f .env || (cp .env.example .env && echo "Created .env from .env.example")

setup: env ## Install all dependencies (pnpm + uv)
	pnpm install
	cd services/ai && uv sync

infra: env ## Start Postgres, Redis and S3 storage (Docker)
	$(COMPOSE) up -d --wait postgres redis storage
	$(COMPOSE) up storage-init
	cd apps/api && node --env-file=../../.env scripts/storage-setup.ts

up: infra ## Start infra + run migrations + NestJS API container
	$(COMPOSE) --profile api up -d --build --wait api

down: ## Stop all containers (data volumes are kept)
	$(COMPOSE) --profile api --profile observability down

reset: ## Stop containers AND delete local data volumes (asks first)
	@read -p "Delete all local Postgres/Redis/storage data? [y/N] " ans && [ "$$ans" = y ]
	$(COMPOSE) --profile api --profile observability down -v

ps: ## Show container status
	$(COMPOSE) --profile api --profile observability ps

logs: ## Tail container logs
	$(COMPOSE) --profile api logs -f --tail=100

migrate: ## Apply DB migrations from the host
	pnpm --filter @lp/api build
	$(WITH_ENV) pnpm --filter @lp/api db:migrate

api: ## Run the NestJS API natively with hot reload (instead of the container)
	$(WITH_ENV) PORT=$$API_PORT pnpm --filter @lp/api dev

ai: ## Run the Python ai-api and ai-worker natively (Metal access); Ctrl-C stops both
	@trap 'kill 0' INT TERM; \
	  (cd services/ai && uv run ai-api) & \
	  (cd services/ai && uv run ai-worker) & \
	  wait

ai-api: ## Run only the Python internal API
	cd services/ai && uv run ai-api

ai-worker: ## Run only the Python queue worker
	cd services/ai && uv run ai-worker

web: ## Run the Next.js dev server on http://localhost:4010
	$(WITH_ENV) pnpm --filter @lp/web dev

models: ## Pull the default local Ollama models (~11–12 GB; skips models already present)
	@for m in $(OLLAMA_MODELS); do ollama pull $$m; done

obs: ## Start Grafana + OTel collector (Grafana on http://localhost:3011)
	$(COMPOSE) --profile observability up -d observability
	@echo "Set OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4328 and OTEL_EXPORTER_OTLP_ENDPOINT_DOCKER=http://observability:4318 in .env"

contracts: ## Regenerate TS + Pydantic contracts from packages/contracts
	pnpm --filter @lp/contracts generate

test: ## Unit tests (no services needed)
	pnpm --filter @lp/api test
	pnpm --filter @lp/web test
	cd services/ai && uv run pytest

test-integration: ## Integration tests (needs `make infra && make migrate`; Ollama for the ollama-marked ones)
	pnpm --filter @lp/api test:integration
	cd services/ai && uv run pytest -m integration

lint: ## Lint + format checks
	pnpm --filter @lp/api lint
	cd services/ai && uv run ruff check . && uv run ruff format --check .

typecheck: ## Static type checks
	pnpm -r --if-present typecheck
	cd services/ai && uv run mypy

check: lint typecheck test ## Everything CI runs without services
	pnpm --filter @lp/contracts check

upload: ## Upload a PDF and follow processing: make upload FILE=book.pdf [SPACE=id | SPACE_TITLE="Marketing"]
	cd apps/api && node scripts/upload.ts $(abspath $(FILE)) $(if $(SPACE),--space $(SPACE)) $(if $(SPACE_TITLE),--space-title "$(SPACE_TITLE)")

parse: ## Parse a local PDF without the stack and print a summary: make parse FILE=book.pdf
	cd services/ai && uv run python scripts/parse_file.py $(abspath $(FILE))

spike-queue: ## Cross-language queue scenarios, re-run after porting (needs `make infra` + `WORKER_QUEUES=lp-spike make ai-worker`)
	cd apps/api && node --env-file=../../.env scripts/spikes/queue-producer.ts
