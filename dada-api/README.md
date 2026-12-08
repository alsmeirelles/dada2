# DADA API

Python API for the DADA annotation App and active-learning system. The service
is developed independently from the browser App while sharing the versioned v1
contract.

The service includes the FastAPI application foundation, PostgreSQL/Alembic
persistence, Redis connectivity, identity and project authorization, dataset
ingestion, annotation batches, the consensus-resolution engine, and the
acquisition loop.

See:

- [API implementation plan](docs/api-implementation-plan.md)
- [Development and local operation](docs/development.md)
- [App/API contract](../dada-app/docs/api-contract.md)

Copy `.env.example` to `.env` and configure the local credentials. Then run:

```bash
make dev
```

The target installs dependencies, starts PostgreSQL and Redis and applies
migrations before starting the API, relay, and workers. Press `Ctrl-C` to
stop the API and workers. Run `make infra-down` to stop PostgreSQL and Redis.
Use `make dev CELERY_POOL=solo` if your platform requires Celery's solo pool.

Run the ingestion worker alongside the API wherever image uploads are enabled.
It uses the same PostgreSQL database and must have access to the same upload
parts and media directories. Apply `make migrate` before starting either
process. Verification resumes from database checkpoints after a worker restart.
`DADA_INGESTION_WORKERS` sets the number of image worker processes and defaults
to 4. Run the worker under a process supervisor in production.

The upload completion endpoint returns HTTP 202 when verification is queued.
Poll `GET /api/v1/uploads/{upload_id}/progress` for counts and the final status.

The individual service targets are listed by `make help`.

To discard an incompatible local development database and migrate a fresh one,
run `make rebuild`, then rerun `make bootstrap-admin`. The rebuild command
deletes the local PostgreSQL Compose volume and refuses to run unless
`DADA_ENVIRONMENT=development`.

The default API URL is `http://localhost:8000`; liveness and readiness are
available at `/health` and `/ready`.

A migrated database has no users and no route that can create the first one, so
`make bootstrap-admin` is required before the first login. It is idempotent and
safe to rerun.
