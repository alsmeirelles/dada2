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

To reset local development, stop the API and workers and run `make rebuild`,
then rerun `make bootstrap-admin`. With `DADA_ENVIRONMENT=development`, rebuild
erases the contents of the local PostgreSQL and Redis bind mounts, starts both
services using the current `.env`, and applies the latest Alembic migration to
the local PostgreSQL instance. The previous database password is unnecessary.
Use dedicated local data directories for these mounts.

The default API URL is `http://localhost:8000`; liveness and readiness are
available at `/health` and `/ready`.

A migrated database has no users and no route that can create the first one, so
`make bootstrap-admin` is required before the first login. It is idempotent and
safe to rerun.

## Server deployment with Docker

`Dockerfile` and `compose.server.yaml` run PostgreSQL, Redis, the migrations,
the API, the relay, and every worker on a GPU server. Only `worker-learning`
and `worker-assistance` reserve the GPU. The defaults target the DGX V100,
whose driver supports CUDA 12.4 at most.

`worker-learning` uses Celery's solo pool: training starts DataLoader processes,
which the prefork pool forbids. The relay still fails a run that exceeds
`DADA_LEARNING_TIMEOUT_SECONDS`.

Copy `.env.example` to `.env` for a fresh deployment. For an existing deployment,
merge the new settings into the existing file and keep its credentials. Compose
reads image versions, published ports, host storage paths, and build arguments
from this file. Containers connect to `postgres` and `redis` on the Compose
network. Host tools use the host addresses and published ports from `.env`.

| Variable | Server value |
| --- | --- |
| `DADA_POSTGRES_USER`, `DADA_POSTGRES_PASSWORD`, `DADA_POSTGRES_DB` | Credentials and database name shared by PostgreSQL and its clients. Use the existing credentials when moving an initialized cluster. |
| `DADA_JWT_SECRET_KEY` | Set a fresh secret for a new deployment. |
| `DADA_REFRESH_COOKIE_SECURE` | Set to `false` while the API is served over plain HTTP. |
| `DADA_CORS_ORIGINS` | The App origin. |
| `DADA_ENVIRONMENT` | `development` also lists the deterministic solution, which runs the acquisition loop without a model. |
| `DADA_GPU` | GPU index for the learning and assistance workers. |
| `DADA_API_PORT` | Published host port. If upgrading, move any previous `DADA_API_HOST_PORT` value here. |
| `DADA_BASE_IMAGE`, `DADA_TORCH_INDEX`, `DADA_TORCH_VERSION`, `DADA_TORCHVISION_VERSION` | Update together when changing CUDA versions. |
| `DADA_PYTHON_VERSION` | Python version used for the server image. |

Other Python package versions come from `uv.lock`. Compose passes build
arguments to the Dockerfile and injects runtime credentials when starting
containers.

| Task | Command |
| --- | --- |
| Build and start | `make server-up` |
| Create the first administrator | `make server-bootstrap-admin` |
| Service states | `docker compose -f compose.server.yaml ps` |
| Logs of one service | `docker compose -f compose.server.yaml logs -f worker-learning` |
| Stop, keeping the data | `make server-down` |

Run these targets from `dada-api`. Set `DADA_SEED_ADMIN_PASSWORD` in `.env` or
remove that entry to enter the password at the hidden prompt. The bootstrap
command is safe to rerun and keeps the password of an existing administrator.

PostgreSQL and Redis use host bind mounts. The local project uses
`DADA_LOCAL_POSTGRES_DATA_DIR` and `DADA_LOCAL_REDIS_DATA_DIR`. The server uses
`DADA_SERVER_POSTGRES_DATA_DIR` and `DADA_SERVER_REDIS_DATA_DIR`. Redis persists
its queue and result data with the append-only file. Server API and worker
containers share the host folders set by `DADA_MEDIA_ROOT`,
`DADA_UPLOAD_PARTS_ROOT`, and `DADA_CACHE_DIR`. The starting models are
downloaded on first use. Keep media and upload parts in separate trees.

Before switching an existing installation, stop the previous stack and keep its
volumes. For a same-major PostgreSQL move, copy the complete, stopped cluster
from the old `postgres-data` volume into the empty configured host folder,
preserving ownership and permissions. Use a logical dump and restore when moving
between PostgreSQL major versions. For a previous server installation, copy the
`media/` and `upload-parts/` subfolders from `dada-data` and the contents of
`dada-cache` to the corresponding empty host folders. Verify the migrated
application before retiring the originals. Drain the previous Redis queues
before shutdown because the previous Compose configuration ran Redis in memory.

| Symptom | Cause or check |
| --- | --- |
| Build stops at `uv export --locked` | `uv.lock` is out of date with `pyproject.toml`; run `uv lock` |
| Build stops at `uv pip check` | The message names the incompatible packages |
| Build stops at the CUDA assertion | `DADA_BASE_IMAGE` and `DADA_TORCH_INDEX` point to different CUDA versions |
| A GPU worker does not start and the error mentions `cuda>=` | The server driver is older than the CUDA of `BASE_IMAGE` |
| `api`, relay, or workers do not start | `migrate` failed; read `logs migrate` |
| `api` is unhealthy | `curl http://localhost:8000/ready` names the failing dependency |
| A worker does not use the GPU | `docker compose -f compose.server.yaml exec worker-learning python -c "import torch; print(torch.__version__, torch.cuda.is_available(), torch.cuda.get_device_name(0))"` |
| Training stops with a DataLoader or bus error | Raise `shm_size` of `worker-learning` |
