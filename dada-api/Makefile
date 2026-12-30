SHELL := /usr/bin/env bash
.SHELLFLAGS := -e -o pipefail -c

ifneq (,$(wildcard .env))
include .env
export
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
	  'sync             Install locked runtime dependencies.' \
	  'sync-dev         Install locked runtime, development, and consensus dependencies.' \
	  'infra-up         Start PostgreSQL and Redis and wait for health.' \
	  'infra-down       Stop local infrastructure and keep its data.' \
	  'rebuild          Reset the local database and Redis, then migrate.' \
	  'migrate          Upgrade the database explicitly to the migration head.' \
	  'migration-check  Fail if ORM metadata differs from migration head.' \
	  'bootstrap-admin  Create the initial administrator. Safe to rerun.' \
	  'dev              Set up and run the complete local API stack.' \
	  'run              Run the API; does not migrate or seed the database.' \
	  'worker-ingestion Verify and register queued image uploads.' \
	  'consensus        Run the consensus relay and both worker queues together.' \
	  'relay            Run the consensus outbox relay.' \
	  'worker-standard  Run the classification and detection consensus worker.' \
	  'worker-mask      Run the segmentation consensus worker.' \
	  'worker-learning  Run the active-learning worker.' \
	  'worker-assistance Run the assisted-annotation worker.' \
	  'openapi          Export the generated OpenAPI document.' \
	  'lint             Run Ruff lint and formatting checks.' \
	  'test             Run the pytest suite.' \
	  'check            Run all local quality gates.'

.PHONY: sync sync-dev
sync:
	uv sync --frozen

sync-dev:
	uv sync --extra dev --extra consensus --frozen

.PHONY: infra-up infra-down rebuild
infra-up:
	docker compose up -d --wait postgres redis

infra-down:
	docker compose down

rebuild:
	@if [[ '$(DADA_ENVIRONMENT)' != 'development' ]]; then \
		printf '%s\n' 'Refusing to rebuild: DADA_ENVIRONMENT must be development.' >&2; \
		exit 1; \
	fi
	$(MAKE) infra-up
	docker compose exec -T postgres sh -ec 'dropdb --force --if-exists -U "$$POSTGRES_USER" "$$POSTGRES_DB"; createdb -U "$$POSTGRES_USER" "$$POSTGRES_DB"'
	docker compose exec -T redis redis-cli FLUSHALL SYNC
	$(MAKE) migrate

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
