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

## Server deployment with Docker

`Dockerfile` and `compose.server.yaml` run PostgreSQL, Redis, the migrations,
the API, the relay, and every worker on a GPU server. Only `worker-learning`
and `worker-assistance` reserve the GPU. The defaults target the DGX V100,
whose driver supports CUDA 12.4 at most.

`worker-learning` uses Celery's solo pool: training starts DataLoader processes,
which the prefork pool forbids. The relay still fails a run that exceeds
`DADA_LEARNING_TIMEOUT_SECONDS`.

The versions tied to the GPU are the arguments at the top of the `Dockerfile`.
Change them together:

| Argument | Default |
| --- | --- |
| `BASE_IMAGE` | `nvidia/cuda:12.4.1-cudnn-runtime-ubuntu22.04` |
| `PYTHON_VERSION` | `3.11` |
| `TORCH_INDEX` | `https://download.pytorch.org/whl/cu124` |
| `TORCH_VERSION` | `2.6.0` |
| `TORCHVISION_VERSION` | `0.21.0` |

Every other package comes from `uv.lock`.

Copy `.env.example` to `.env`. The Compose file sets the database URL, the Redis
URL, and the storage roots itself. Review these values:

| Variable | Server value |
| --- | --- |
| `DADA_POSTGRES_PASSWORD` | Letters and digits only, since it is part of the database URL (`openssl rand -hex 24`) |
| `DADA_JWT_SECRET_KEY` | A new secret (`openssl rand -hex 32`) |
| `DADA_REFRESH_COOKIE_SECURE` | `false` while the API is served over plain HTTP |
| `DADA_CORS_ORIGINS` | The App origin |
| `DADA_ENVIRONMENT` | `development` also lists the deterministic solution, which runs the acquisition loop without a model |
| `DADA_GPU` | GPU index for the learning and assistance workers; defaults to `0` |
| `DADA_API_HOST_PORT` | Host port of the API; defaults to `8000` |

| Task | Command |
| --- | --- |
| Build and start | `docker compose -f compose.server.yaml up -d --build` |
| Create the first administrator | `docker compose -f compose.server.yaml run --rm api dada-api bootstrap-admin` |
| Service states | `docker compose -f compose.server.yaml ps` |
| Logs of one service | `docker compose -f compose.server.yaml logs -f worker-learning` |
| Stop, keeping the data | `docker compose -f compose.server.yaml down` |

The database, the media, and the downloaded starting models live in the
`postgres-data`, `dada-data`, and `dada-cache` volumes. The starting models are
downloaded on first use.

| Symptom | Cause or check |
| --- | --- |
| Build stops at `uv export --locked` | `uv.lock` is out of date with `pyproject.toml`; run `uv lock` |
| Build stops at `uv pip check` | The message names the incompatible packages |
| Build stops at the CUDA assertion | `BASE_IMAGE` and `TORCH_INDEX` point to different CUDA versions |
| A GPU worker does not start and the error mentions `cuda>=` | The server driver is older than the CUDA of `BASE_IMAGE` |
| `api`, relay, or workers do not start | `migrate` failed; read `logs migrate` |
| `api` is unhealthy | `curl http://localhost:8000/ready` names the failing dependency |
| A worker does not use the GPU | `docker compose -f compose.server.yaml exec worker-learning python -c "import torch; print(torch.__version__, torch.cuda.is_available(), torch.cuda.get_device_name(0))"` |
| Training stops with a DataLoader or bus error | Raise `shm_size` of `worker-learning` |
