SHELL := /usr/bin/env bash
.SHELLFLAGS := -e -o pipefail -c

SERVER_COMPOSE := docker compose -f compose.server.yaml
SERVER_TARGETS := server-up server-bootstrap-admin server-down

# Let Compose parse .env for server commands, including quoted credentials.
ifneq (,$(filter-out help $(SERVER_TARGETS),$(MAKECMDGOALS)))
ifneq (,$(wildcard .env))
include .env
export
endif
endif

DADA_API_HOST ?= 0.0.0.0
DADA_API_PORT ?= 8000
DADA_ENVIRONMENT ?= development
UV_CACHE_DIR ?= .uv-cache
CELERY_POOL ?= prefork
DADA_CONSENSUS_STANDARD_MEMORY_BYTES ?= 1073741824
DADA_CONSENSUS_MASK_MEMORY_BYTES ?= 4294967296
export UV_CACHE_DIR DADA_ENVIRONMENT

.DEFAULT_GOAL := help

.PHONY: help
help:
	@printf '%s\n' \
	  'Server deployment' \
	  '  server-up               Build and start the full Docker Compose stack.' \
	  '  server-bootstrap-admin  Create the initial server administrator.' \
	  '  server-down             Stop the server stack and keep its data.' \
	  '' \
	  'Local development' \
	  '  dev                     Set up and run the complete local API stack.' \
	  '  run                     Run the API with live reload.' \
	  '  sync                    Install locked runtime dependencies.' \
	  '  sync-dev                Install locked runtime, development, and consensus dependencies.' \
	  '' \
	  'Local infrastructure and database' \
	  '  infra-up                Start PostgreSQL and Redis and wait for health.' \
	  '  infra-down              Stop local infrastructure and keep its data.' \
	  '  rebuild                 Erase local PostgreSQL and Redis data and migrate a fresh database.' \
	  '  migrate                 Upgrade the local database to the migration head.' \
	  '  bootstrap-admin         Create the initial local administrator.' \
	  '' \
	  'Local workers' \
	  '  consensus               Run the consensus relay and both consensus workers.' \
	  '  relay                   Run the consensus outbox relay.' \
	  '  worker-ingestion        Verify and register queued image uploads.' \
	  '  worker-standard         Run the classification and detection consensus worker.' \
	  '  worker-mask             Run the segmentation consensus worker.' \
	  '  worker-learning         Run the active-learning worker.' \
	  '  worker-assistance       Run the assisted-annotation worker.' \
	  '' \
	  'Checks and API schema' \
	  '  check                   Run all local quality gates.' \
	  '  lint                    Run Ruff lint and formatting checks.' \
	  '  test                    Run the pytest suite.' \
	  '  migration-check         Check Alembic migrations against ORM metadata.' \
	  '  openapi                 Export the generated OpenAPI document.'

.PHONY: $(SERVER_TARGETS)
server-up:
	$(SERVER_COMPOSE) up -d --build --wait

server-bootstrap-admin:
	$(SERVER_COMPOSE) run --rm api dada-api bootstrap-admin

server-down:
	$(SERVER_COMPOSE) down

.PHONY: sync sync-dev
sync:
	uv sync --frozen

sync-dev:
	uv sync --extra dev --extra consensus --frozen

.PHONY: infra-up infra-down rebuild
infra-up:
	docker compose -f compose.yaml up -d --wait postgres redis

infra-down:
	docker compose -f compose.yaml down

rebuild:
	@if [[ "$$DADA_ENVIRONMENT" != development ]]; then \
		printf '%s\n' 'Refusing to rebuild: DADA_ENVIRONMENT must be development.' >&2; \
		exit 1; \
	fi
	docker compose -f compose.yaml stop postgres redis
	# Use container root to remove files owned by the database services.
	docker compose -f compose.yaml run --rm -T --no-deps --user 0 --entrypoint sh postgres -ec 'cd /var/lib/postgresql/data; rm -rf -- * .[!.]* ..?*'
	docker compose -f compose.yaml run --rm -T --no-deps --user 0 --entrypoint sh redis -ec 'cd /data; rm -rf -- * .[!.]* ..?*'
	$(MAKE) infra-up
	$(MAKE) migrate DADA_DATABASE_URL= DADA_POSTGRES_HOST=127.0.0.1

.PHONY: migrate migration-check
migrate:
	uv run alembic upgrade head

migration-check:
	uv run alembic check

.PHONY: bootstrap-admin
bootstrap-admin:
	uv run dada-api bootstrap-admin

.PHONY: run
run:
	uv run uvicorn dada_api.main:app --host '$(DADA_API_HOST)' --port '$(DADA_API_PORT)' --reload --reload-dir dada_api

.PHONY: relay worker-standard worker-mask worker-learning worker-assistance worker-ingestion
worker-ingestion:
	uv run dada-api ingestion-worker

relay:
	uv run dada-api consensus-relay

worker-standard:
	uv run celery -A dada_api.workers.celery_app worker -Q consensus.standard -n 'standard@%h' --pool '$(CELERY_POOL)' -c 4 --max-memory-per-child $$(( $(DADA_CONSENSUS_STANDARD_MEMORY_BYTES) / 1024 ))

worker-mask:
	uv run celery -A dada_api.workers.celery_app worker -Q consensus.mask -n 'mask@%h' --pool '$(CELERY_POOL)' -c 1 --max-memory-per-child $$(( $(DADA_CONSENSUS_MASK_MEMORY_BYTES) / 1024 ))

worker-learning:
	uv run celery -A dada_api.workers.celery_app worker -Q learning -n 'learning@%h' --pool '$(CELERY_POOL)' -c 1

worker-assistance:
	uv run celery -A dada_api.workers.celery_app worker -Q assistance -n 'assistance@%h' --pool '$(CELERY_POOL)' -c 1

# Give each service its own process group so shutdown reaches worker children.
define supervise
	@set -m; \
	pids=(); \
	cleanup() { \
		trap - EXIT INT TERM; \
		for pid in "$${pids[@]}"; do kill -TERM -- "-$$pid" 2>/dev/null || true; done; \
		wait "$${pids[@]}" 2>/dev/null || true; \
	}; \
	trap cleanup EXIT; \
	trap 'exit 130' INT; \
	trap 'exit 143' TERM; \
	$(foreach target,$(1),$(MAKE) $(target) & pids+=($$!);) \
	status=0; wait -n "$${pids[@]}" || status=$$?; \
	printf '%s\n' 'A service exited. Stopping the remaining services.' >&2; \
	exit "$$(( status == 0 ? 1 : status ))"
endef

.PHONY: dev consensus
dev:
	@if [[ "$$DADA_ENVIRONMENT" != development ]]; then \
		printf '%s\n' 'The dev target requires DADA_ENVIRONMENT=development.' >&2; \
		exit 1; \
	fi
	$(MAKE) sync-dev
	$(MAKE) infra-up
	$(MAKE) migrate
	$(call supervise,run relay worker-standard worker-mask worker-learning worker-assistance worker-ingestion)

consensus:
	$(call supervise,relay worker-standard worker-mask)

.PHONY: openapi
openapi:
	uv run dada-api export-openapi --output openapi.json

.PHONY: lint test check
lint:
	uv run ruff check dada_api tests alembic
	uv run ruff format --check dada_api tests alembic

test:
	uv run pytest

check: lint test openapi
	git diff --exit-code -- openapi.json
