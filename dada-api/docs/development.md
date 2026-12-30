# DADA API Development

This guide covers the Phase 0 service foundation, the Phase 1 identity, session,
and authorization layer, the Phase 2 project setup, membership, and annotation
policy, the Phase 3 ingestion and media store, the Phase 4 user administration,
activation, and annotation batches, and the Phase 6 consensus-resolution engine.
Concrete active-learning and GPU workers are intentionally not part of these
phases.

## Prerequisites

- Python 3.11 or newer
- `uv`
- Docker with Compose v2

Copy `.env.example` to `.env` and replace development credentials when the
services are reachable outside your machine. Never commit `.env`.

## Start the service

```bash
make dev
```

`make dev` installs dependencies, brings up PostgreSQL and Redis, applies
migrations, and creates the initial administrator. It then runs the API,
outbox relay, and workers together. Press `Ctrl-C` to stop the foreground
services and use `make infra-down` to stop PostgreSQL and Redis.

The default install deliberately excludes CUDA and model packages. When the
concrete learning implementation is developed later, install its isolated
dependency extra with `uv sync --extra learning`.

The API listens on `http://localhost:8000` by default. `GET /health` is a
dependency-free liveness probe. `GET /ready` returns success only when
PostgreSQL and Redis respond and PostgreSQL is at the Alembic migration head.
API startup checks neither creates nor upgrades tables. Run `make migrate`
explicitly during deployment.

Local PostgreSQL and Redis use host bind mounts. `make infra-down` stops
containers and keeps their data.

## Quality gates

```bash
make lint
make test
make migration-check
make openapi
make check
```

The normal test suite skips external-service integration tests. With the
Compose services migrated and healthy, run them with:

```bash
DADA_RUN_INTEGRATION=1 make test
```

`make openapi` writes `openapi.json`. The committed file is the API contract
artifact and CI fails when generated output differs.

## Configuration

Settings use the `DADA_` prefix and are documented in `.env.example`: database
and Redis URLs, CORS origins, trace/log settings, capability limits, upload
chunk size, storage roots, JWT/cursor signing secrets, refresh credential
lifetime and cookie policy, and the bootstrap administrator identity. `VITE_*`
settings belong to the App and must not be copied into the API environment.

The official `postgres:17-alpine` and `redis:7.4-alpine` images are used for
local infrastructure. Redis is disposable; PostgreSQL is authoritative.

### Storage roots

Ingested bytes live on the filesystem, under two separately configured roots:

| Setting | Holds | Default |
| --- | --- | --- |
| `DADA_MEDIA_ROOT` | Promoted, verified media | `var/media` |
| `DADA_UPLOAD_PARTS_ROOT` | In-flight upload parts | `var/upload-parts` |

Relative values resolve against the `dada-api` directory; both are resolved to
absolute paths at startup. Startup refuses a configuration where they are equal:
cancelling an upload purges the parts root outright, so promoted media must
never sit inside that blast radius.

On the shared server these are host paths bind-mounted into the API container.
Neither path is ever exposed to a client. `services/storage.py` is the only
module that touches the filesystem, so migrating to an object store later
replaces that module without changing any route or the App.

Both roots are created on first use, never at import time, so the application
factory keeps its no-startup-side-effects guarantee.

## Administrator bootstrap

A migrated database contains no users, and no HTTP route can create the first
one. The initial administrator is created from the command line:

```bash
make bootstrap-admin
```

The command reads `DADA_SEED_ADMIN_USERNAME`, `DADA_SEED_ADMIN_DISPLAY_NAME`,
and `DADA_SEED_ADMIN_PASSWORD`. Anything left unset is prompted for
interactively, with the password read without echo. The password is hashed with
Argon2 and is never logged or stored in plaintext.

The command is safe to rerun: repeating it with the same username reports the
existing administrator and leaves the stored password hash untouched. Repeating
it with a *different* username is refused with a non-zero exit code rather than
resolved by guessing. Changing which identity is the bootstrap administrator
requires the explicit command:

```bash
uv run dada-api replace-bootstrap-admin
```

Replacement creates the new administrator and repoints the bootstrap record at
it, then asks whether the previous administrator should lose its global
authority. The previous account always survives; only the flag is at stake. A
run with no answer available — non-interactive, or standard input at EOF —
keeps that authority, because withdrawing someone's access is never the safe
default to assume.

API startup neither creates nor resets credentials.

## User administration

Once the first administrator exists, further accounts are created over HTTP.
These routes are global authority: they require `is_administrator` and are not
reachable through any project role, however senior.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/api/v1/users` | Cursor-paginated list, optional `active` filter |
| `POST` | `/api/v1/users` | Create an account |
| `GET` | `/api/v1/users/{user_id}` | Read one account |
| `PATCH` | `/api/v1/users/{user_id}` | Versioned update of profile and access |
| `POST` | `/api/v1/users/{user_id}/reset-password` | Administrator password reset |
| `DELETE` | `/api/v1/users/{user_id}` | Terminal removal, version in `If-Match` |
| `POST` | `/api/v1/auth/me/password` | Any active user changes their own password |

`username` is immutable after creation and is simply absent from the update
contract. `display_name`, `is_active`, and `is_administrator` are editable with
an optimistic `version`; a stale one returns `409 version_conflict`.

Deletion is terminal and carries the expected version in `If-Match` — the bare
number, quotes tolerated. A missing or unreadable header is
`400 invalid_if_match`. Deletion is refused with `409 user_in_use` while
anything still references the account: an owned project, an audit entry the
user authored, the bootstrap record, a snapshotted consensus group, or an
assignment. Those references exist so history stays truthful, so
`is_active=false` is the reversible way to withdraw access instead.

Two protections guard the installation. Withdrawing administration or access
from the only active administrator returns `409 last_active_administrator`,
which is checked first because it is the more specific fact. With another
administrator still active, an administrator withdrawing their *own* access
returns `409 self_administration_change`. Demoting a peer stays allowed.

Password reset, self-service change, and deactivation revoke every refresh
session the target holds. Deletion removes them outright. Passwords are 8–128
characters and never appear in a response, a log line, or an audit payload.

## Sessions and refresh credentials

`POST /api/v1/auth/token` returns a short-lived bearer access token and sets a
refresh cookie. `POST /api/v1/auth/refresh` rotates that credential and returns
a new access token; `POST /api/v1/auth/logout` revokes the session.

Rotation is single-use. Presenting a credential that was already rotated is
treated as a replay: the request fails with `refresh_token_replayed` and every
credential in that rotation family is revoked.

The cookie is `HttpOnly`, `SameSite`, scoped to `/api/v1/auth`, and `Secure` by
default. Keeping it first-party requires App and API to share one origin, which
the deployment topology provides with a local reverse proxy (Nginx) in front of
both. Set `DADA_REFRESH_COOKIE_SECURE=false` only for plain-HTTP local
development; leave it `true` everywhere else.

## Authorization

Global authority is the `is_administrator` flag on a user. Authority inside a
project comes from project membership with the roles `owner`, `manager`,
`annotator`, and `viewer`.

Every project-scoped decision goes through one function in
`dada_api/services/authorization.py`; routes never decide for themselves. A
global administrator passes every project check with owner-equivalent
authority, while `owner_id` keeps recording the truthful creator.

## Project setup

Projects, ordered classes, membership, and the default annotation policy are
live. Creating a project writes the project, its owner's membership row, and a
`single`-mode policy in one transaction, because project authority is resolved
from membership rather than from `owner_id`.

Membership is granted to an existing username. Email invitation is deferred, so
an unknown username is `404 user_not_found` rather than a pending invitation. A
project keeps exactly one owner, enforced by a partial unique index; removing,
demoting, or duplicating that owner returns `409 sole_owner_protected`.

The default policy is `single` or `consensus`. A consensus policy needs at least
two distinct project members whose role carries annotation authority (`owner`,
`manager`, or `annotator`) and a resolver advertised for the project's task.
Policy edits are optimistically versioned; a stale `version` returns `409`.
Later phases snapshot this default into each annotation batch, so editing it
never changes work already in flight.

Membership and policy changes write an audit entry in the same transaction as
the change, carrying the request's trace ID.

`POST /api/v1/projects/{id}/activate` validates prerequisites and reports what
is missing before doing anything. See [Activation and batches](#activation-and-batches).

## Consensus resolvers

Each task has exactly one top-level resolver pipeline, advertised with its
selectable strategies and typed parameter descriptors through
`GET /api/v1/capabilities` (`consensus_pipelines`):

| Task | Pipeline |
| --- | --- |
| `classification` | `statistical_class_consensus` |
| `detection` | `two_stage_detection_consensus` |
| `segmentation` | `two_stage_segmentation_consensus` |

`dada_api/consensus/catalog.py` is the single catalog. A consensus policy names
the task's pipeline as `resolver`. Its `parameters` and `review_thresholds` are
closed, typed configurations:

- omitted values take their defaults;
- unknown keys, out-of-bounds values, and vote thresholds at or below 1/2
  return `422 invalid_resolver_configuration`;
- `resolver_version` is written by the API.

Migration `0010` moved the provisional Phase 2 identifiers (`majority_vote`,
`two_stage_box_fusion`, `two_stage_mask_fusion`) onto these pipelines with
their default configuration.

A strategy whose dependency is missing or incompatible, whose resource profile
is unvalidated, or that an operator quarantined stays listed with its
`unavailable_reason`. Nothing is ever substituted for it. Decisions are
recorded in [phase_6.md](phases/phase_6.md#decisões).

## Dataset ingestion

A client builds a local manifest, creates a session, sends chunks, and completes
the session:

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `POST` | `/api/v1/projects/{project_id}/uploads` | Create a session from a manifest |
| `PUT` | `/api/v1/uploads/{upload_id}/files/{client_file_id}` | Send one verified chunk |
| `POST` | `/api/v1/uploads/{upload_id}/complete` | Queue verification and return HTTP 202 |
| `GET` | `/api/v1/uploads/{upload_id}` | Status and per-file progress |
| `GET` | `/api/v1/uploads/{upload_id}/progress` | Verification counts and final status |
| `DELETE` | `/api/v1/uploads/{upload_id}` | Cancel and purge parts |
| `GET` | `/api/v1/projects/{project_id}/media` | Paginated media inventory |

Each manifest entry is classified as `upload_required`, `already_present`, or
`rejected` with a stable reason. Chunk requests carry `Upload-Offset` and
`X-Chunk-SHA256`; the response acknowledges the next expected offset in both the
`Upload-Offset` header and its body, so an interrupted upload resumes mid-file.

Accepted offsets and verification checkpoints live in PostgreSQL. Run
`make worker-ingestion` alongside the API with access to the same storage.
Completion requests are idempotent. The worker verifies the original bytes,
reads image dimensions, and creates lossless WebP renditions for HEIC/HEIF.
It processes files in parallel and registers the verified inventory in one
transaction. The progress endpoint reports completed checks and any
verification error.

Deduplication is scoped to the project: identical content uploaded twice is
stored once and referenced by two `media` rows, while two projects holding the
same image keep independent copies. This makes deleting a project a single
directory removal with no cross-project reference counting.

## Activation and batches

Activation is the moment a configured project becomes work. The current Phase 4
implementation is superseded by the required [Phase 4.1 annotation-sequence
revision plan](phase-4-annotation-sequence-revision-plan.md): activation must
freeze `dataset_splits` for every image, create complete `test` and `validation`
batches plus the resolved first `initial_training` image batch, copy the
project's default policy onto each, and move the project from `draft` to
`active`.

Random projects may instead prepare a static `single_batch` layout: one
all-images initial annotation batch, no train/validation/test rows, and no
later training or acquisition iterations. Both layouts may use consensus.
Before activation and before assignments exist, an owner/manager may import
YOLO detection or COCO segmentation labels. Imports are audited seed documents
that prefill each annotator's own draft; they are not submissions, votes, or
canonical resolutions.

The test half is drawn from the whole dataset first and the training set from
what remains, so no image can reach both. That ordering is what makes the
evaluation set genuinely held out rather than filtered out later.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/api/v1/projects/{project_id}/batches` | Paginated batch inventory |
| `GET` | `/api/v1/projects/{project_id}/batches/{batch_id}` | Policy snapshot and progress |
| `PATCH` | `/api/v1/projects/{project_id}/batches/{batch_id}` | Edit the policy while `preparing` |
| `POST` | `/api/v1/projects/{project_id}/batches/{batch_id}/start` | Freeze it and generate assignments |

A batch carries a **copy** of the policy, not a reference to it. Editing the
project default afterwards cannot reach work already in flight. The copy is
editable while the batch is `preparing`; after `start` it is frozen and a
further `PATCH` returns `409 policy_locked`, while a second start returns
`409 batch_already_started`.

Starting generates assignments atomically: one per snapshotted annotator per
image in `consensus` mode, and one unclaimed assignment per image in `single`
mode, where the policy names no owner. Validation runs before anything is
created, so a refused start leaves no partial work behind.

Image counts and assignment counts are reported separately, because one image
carries one assignment per configured annotator and the two never coincide in
consensus mode.

### Reproducible selection

Each batch records `selection_strategy`, `selection_seed`, and
`selection_input_fingerprint` — the SHA-256 of the ordered candidate list.
`services/selection.py` touches neither the database nor HTTP, so a stored
selection can be recomputed from those recorded fields and compared.

The seed is generated by the server, never supplied by a client: it is
provenance, not a request parameter. The candidate order is
`(relative_path, id)`, the same order the media inventory route returns, so the
selection input is something a client can already read.

An acquisition batch is created only after all initial image batch items have
accepted resolutions. Those may come directly from single-mode submissions or
from consensus/adjudication. Random acquisition may then select from the
eligible train pool; active learning additionally needs a trained/evaluated
model. Classification active learning selects media; detection and segmentation
select model-proposed object targets within media. The learning port delivers
that orchestration, and the `purpose` column already carries the acquisition
value.

## Deletion and retention

Cancelling an upload and deleting a project both purge immediately and
permanently. There is no restore window in this release.

Database records are committed first and the filesystem tree is removed
afterwards. A storage failure is logged at error level rather than raised: the
domain change already succeeded, and orphaned bytes that nothing references are
preferable to rows describing media the API can no longer serve.

`DELETE /api/v1/projects/{project_id}` is owner-only. Managers may not delete a
project, matching the existing treatment of `activate_project`.

## Current placeholders

The assisted-segmentation inference route remains a `501` placeholder until
Phase 7 block 2. The prototype `/api/v1/queue` routes were removed in Phase 5; see
[Image assignments](#image-assignments-phase-5).

`GET /api/v1/capabilities` is served from validated settings and now advertises
`upload_session_ttl_hours` alongside the existing upload limits, which this
phase began enforcing.

## Dataset preparation (Phase 4.1)

A draft is prepared explicitly once its classes and media are in place, and
activation only locks what preparation materialised. Decision records are in
[phase_4.1.md](phases/phase_4.1.md).

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/api/v1/projects/{project_id}/dataset-layout` | Layout, split sizes, batches, training pool, import |
| `POST` | `/api/v1/projects/{project_id}/dataset-layout/prepare` | Draw the split and open the initial batches |
| `DELETE` | `/api/v1/projects/{project_id}/dataset-layout` | Discard the preparation and its import |

`dataset_layout` and `acquisition_strategy` are chosen at project creation.
`split` requires `iteration_batch_size`; `initial_training_size` is optional
and falls back to it. `single_batch` accepts no sizes and only `random`.

Preparing a `split` project draws test from the ordered inventory, validation
from the remainder, and the first training batch from what is left; each batch
records the seed and fingerprint of its own draw. Train images not drawn have
no batch item and form the eligible training pool. Capacity is checked against
the held-out sets and the first batch only (`409 preparation_incomplete` with
`insufficient_media`).

Adding or removing a class, changing a class `display_order`, or promoting new
media resets a prepared draft in the same transaction and records a
`dataset.reset` audit entry with the reason. Renaming or recolouring a class
does not. Batches of a prepared draft cannot be started
(`409 project_not_active`) until activation closes the import review.

## Label import (Phase 4.1)

Owners and managers may seed a prepared draft with existing labels: YOLO
detection sidecars for detection projects and COCO polygon segmentation for
segmentation projects. A project holds at most one import.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `POST` | `/api/v1/projects/{project_id}/annotation-imports` | Open an import from a file manifest |
| `POST` | `/api/v1/annotation-imports/{import_id}/files/{client_file_id}` | Send one whole file |
| `POST` | `/api/v1/annotation-imports/{import_id}/validate` | Parse and report |
| `POST` | `/api/v1/annotation-imports/{import_id}/accept` | Persist the seed documents |
| `GET` | `/api/v1/annotation-imports/{import_id}` | Status, files, and report |
| `DELETE` | `/api/v1/annotation-imports/{import_id}` | Discard an import that is not accepted |

Files are capped by `DADA_MAX_IMPORT_FILE_BYTES` (advertised in
`/capabilities`) and retained verbatim with their digests as provenance. Any
parse error — unsafe or unmatched path, ambiguous or duplicate image, unknown
class index, malformed line, out-of-bounds or self-intersecting geometry, or a
run-length encoded mask — rejects the whole import; it is then discarded and
started again. Activation reports `label_import` while an import is not
accepted. Starting a batch copies each seeded image's objects into the draft
of every assignment on it and keeps the link as provenance; the seed is never
a submission, vote, or resolution.

## Development data reset

Phase 4.1 changes what activation produces, so development projects created
earlier must be removed and rebuilt from their source media. No compatibility
path exists for them. This procedure is for local development databases only
and must never be run against production.

1. Delete each existing project with `DELETE /api/v1/projects/{project_id}` as
   its owner or an administrator. This purges its rows and its media tree.
2. Alternatively, stop the API and workers, run `make rebuild`, then run
   `make bootstrap-admin`. Rebuild requires `DADA_ENVIRONMENT=development`.
   It empties the PostgreSQL and Redis directories mounted by `compose.yaml`,
   restarts both services with the current credentials, and migrates the fresh
   local database to Alembic head. If you use custom bind mounts, dedicate both
   directories to this local stack.
3. Verify that the following returns zero in every column, and that no project
   directory remains under `DADA_MEDIA_ROOT`:

   ```sql
   SELECT (SELECT count(*) FROM projects),
          (SELECT count(*) FROM dataset_splits),
          (SELECT count(*) FROM annotation_batches),
          (SELECT count(*) FROM media);
   ```

4. Recreate the projects through the App from their source folders.

Migration `20260930_0008` (Phase 5) requires every assignment to name its
annotator. It fails on a database that still holds a single-mode batch started
before Phase 5, so run this reset before upgrading such a database.

## Image assignments (Phase 5)

Annotation work is a direct, complete-image assignment: one annotator, one
image. Opening an assignment claims nothing, so every annotator in a consensus
group works the same image independently. Decisions are recorded in
[phase_5.md](phases/phase_5.md#decisões).

| Method | Endpoint | Who | Purpose |
| --- | --- | --- | --- |
| `GET` | `/api/v1/projects/{project_id}/assignments` | assignee | The caller's own queue, with `purpose`/`state` filters and own counts |
| `GET` | `/api/v1/projects/{project_id}/assignments/{assignment_id}` | assignee | Image metadata, a signed image URL, and the current objects |
| `PUT` | `/api/v1/projects/{project_id}/assignments/{assignment_id}/draft` | assignee | Save the draft; `version` must be current |
| `POST` | `/api/v1/projects/{project_id}/assignments/{assignment_id}/submit` | assignee | Immutable submission; send an `Idempotency-Key` |
| `GET` | `/api/v1/media/{media_id}/content` | signed link | Image bytes; the signature and expiry are the authorization |
| `GET` | `/api/v1/projects/{project_id}/batches/{batch_id}/assignments` | owner, manager | Every assignment of a batch, without content |
| `POST` | `/api/v1/projects/{project_id}/assignments/{assignment_id}/reopen` | owner, manager | Give submitted work back as a new revision |
| `POST` | `/api/v1/projects/{project_id}/assignments/{assignment_id}/reassign` | owner, manager | Move the image to another annotator |
| `POST` | `/api/v1/projects/{project_id}/batch-items/{item_id}/cancel` | owner, manager | Return an unresolved training image to the pool |

**Starting a batch.** A single-mode batch deals its images in turn to the
policy group, or to every owner, manager, and annotator when the group is
empty. The current all-group consensus assignment behavior is superseded before
Phase 6 by the [Phase 5.1 cohort and review-assignment revision](phases/phase_5.1.md):
a consensus batch selects and records an initial cohort for each image.

**Assignment lifecycle.** An assignment is `pending`, then `in_progress` after
its first draft save, then `submitted`. `reassigned` and `cancelled` are
terminal. A stale `version` returns `409 version_conflict`. A repeated submit
returns `409 assignment_already_submitted`, or the original response when it
reuses its `Idempotency-Key`. Only the assignee may read or write an
assignment; everyone else gets `403 assignment_not_owned`.

**Validation.** Drafts are checked for structure only. Submissions must also
meet the task and geometry rules, and a failure returns `422 invalid_document`
with one `{object_id, code}` per problem. Detection and segmentation may be
submitted empty; classification needs at least one class.

**Resolution.**

- In single mode the submission becomes version 1 of the image's
  `resolved_annotations` in the same transaction, and a batch whose every
  remaining image is resolved moves to `resolved`.
- In consensus mode the image becomes `awaiting_resolution` once every active
  assignment has submitted. The [consensus engine](#consensus-engine-phase-6)
  resolves it.

**Blindness.** Batch routes are a manager view (`manage_annotation_policy`):
they name the group and count everyone's submissions. Annotators use their own
queue, which carries no peer information.

**Image links.** Each assignment detail carries a path to
`/api/v1/media/{media_id}/content`. The path is signed with
`DADA_JWT_SECRET_KEY` and valid for one hour; a tampered or expired link
returns `403 invalid_media_url`.

**Acquisition strategy.** `PATCH /api/v1/projects/{project_id}` accepts
`acquisition_strategy` on `split` projects, and records the change in the
audit log. A `single_batch` project returns
`422 acquisition_strategy_not_allowed`.

## Consensus engine (Phase 6)

A consensus image is resolved outside the API process, by three processes:

```
API ──commit──> outbox event ──relay──> resolution run ──Celery/Redis──> worker
 ^                                                                          |
 └──────────── result ingested in a PostgreSQL transaction <────────────────┘
```

PostgreSQL holds every run, attempt, proposal, and resolution. Redis only
transports commands, and losing it loses no state: the relay re-sends what was
not finished.

### Running it locally

```bash
make infra-up
make migrate
make run                              # terminal 1: the API
make consensus                        # terminal 2: relay and both worker queues
```

`make consensus` supervises the outbox relay, classification/detection worker,
and segmentation worker in one process. Press `Ctrl-C` to stop all three.
Celery's default `prefork` pool does not run on Windows; use `make consensus
CELERY_POOL=solo` there. With `solo`, the concurrency and per-child memory
flags have no effect.

Only the workers need the `consensus` extra (numpy, SciPy, OpenCV, pandas,
crowd-kit, all exactly pinned); `make sync-dev` installs it. The API and the
relay never import it.

### What the relay does

Every pass (`dada-api consensus-relay --interval 2`) does three things:

1. **Creates runs.** It turns each `consensus.initial_evidence_ready.v1` event
   into a first-round run.
2. **Recovers vanished workers.** A run with no result 60 seconds after its
   hard limit is re-queued. The backoff is 1 minute, then 5 minutes, and a
   run fails `worker_failed` after 3 attempts.
3. **Dispatches.** It sends queued runs while respecting the per-project caps:
   2 standard runs and 1 mask run at a time.

The database decides retries. Each command carries its attempt number, and
Celery acknowledges early, so a redelivered or duplicate message whose attempt
is no longer current is ignored.

### Queues and limits

| Queue | Tasks | Hard timeout | Memory | Worker concurrency |
| --- | --- | --- | --- | --- |
| `consensus.standard` | classification, detection | `DADA_CONSENSUS_STANDARD_TIMEOUT_SECONDS` (300) | `DADA_CONSENSUS_STANDARD_MEMORY_BYTES` (1 GiB) | 4 |
| `consensus.mask` | segmentation | `DADA_CONSENSUS_MASK_TIMEOUT_SECONDS` (900) | `DADA_CONSENSUS_MASK_MEMORY_BYTES` (4 GiB) | 1 |

Each run records the limits it ran under:

- **Timeouts.** Cooperative cancellation arrives 30 seconds before the hard
  limit.
- **Memory.** It is guarded by three things:
  - a pre-flight estimate, which fails `resource_limit` before any work starts;
  - Celery's per-child memory ceiling, which the make targets set;
  - the worker container's limit.

  There is no `RLIMIT_AS`, because it counts the virtual memory numeric
  libraries reserve at import.

### Run outcomes

- **Accepted.** A proposal that meets every frozen gate is accepted
  automatically, in the same transaction that stores it.
- **Escalated.** Otherwise the failing image or candidate cases go to scoped
  reviewers, then a second round, then a manager.
- **Permanent failures.** `invalid_input`, `resolver_output_invalid`,
  `resolver_unavailable`, and `resource_limit` fail permanently at once, and
  the image goes to a manager.
- **Cancelled.** A cancelled run is force-failed 30 seconds after the request
  when the worker has not stopped.

Owners and managers work the cases through the resolution routes listed in
`dada-app/docs/api-contract.md` ("Phase 6 implemented shapes"). Those routes
cover the queue, the evidence, retries, run cancellation, edit leases,
adjudication, annotator performance, and resolver eligibility.

### Quarantine

Five `resolver_output_invalid` or `resource_limit` failures of one pipeline
version within ten minutes quarantine it. New runs then fail
`resolver_unavailable`, and `/capabilities` reports `quarantined`.

```bash
uv run dada-api resolver-quarantine list
uv run dada-api resolver-quarantine add two_stage_detection_consensus@1.0.0 \
  --reason "Wrong boxes on the night set." --by admin
uv run dada-api resolver-quarantine release two_stage_detection_consensus@1.0.0 \
  --reason "Fixed in the deployed worker." --by admin
```

`--by` must name an active administrator. A release runs the pipeline's
packaged health fixture first: three identical documents must resolve to the
known answer, identically twice. If the fixture fails, the quarantine stays.
Both commands write an audit entry.

### Tests

Integration tests call the worker's task body directly, with no broker. They
install the scripted fake adapter (`dada_api.consensus.fake.ScriptedPipeline`)
through `dada_api.consensus.pipeline.ADAPTERS`, or run the real pipelines.
Pure pipeline tests replay the committed golden fixtures under
`tests/fixtures/consensus/`.

## Acquisition loop (Phase 7)

Once every image of the test, validation, and initial-training batches has an
accepted resolution, the loop opens acquisition iterations on its own. Each
batch that becomes `resolved` writes a `learning.batch_resolved.v1` outbox
event, and the relay that already runs for consensus opens the next
iteration:

- **Random acquisition** draws the batch in the relay itself and opens it in
  `preparing`.
- **Active learning** writes immutable manifests (`dada-coco-pai/1`) of the
  accepted training data, the eligible pool, and, when an evaluation is due,
  validation and test, under `<media root>/<project>/learning/snapshots/`. A
  run then goes to the Celery queue `learning`, where the project's solution
  evaluates and selects. The API validates the answer and opens the batch in
  `preparing`.

A manager starts every acquisition batch from the batches page, as with the
initial batches. Decisions and their reasons are in
[Phase 7](phases/phase_7.md#decisões).

### Running it locally

```bash
make run                              # terminal 1: the API
make consensus                        # terminal 2: relay and consensus workers
make worker-learning                  # terminal 3: the active-learning worker
make worker-assistance                # terminal 4: the assisted-annotation worker
```

On Windows, use `CELERY_POOL=solo` with the workers. In `development` and
`test`, the catalog includes a `deterministic` solution that needs no model
or GPU, so the whole loop, object targets, and assisted annotation can be
exercised locally.

The `dada` solution is listed everywhere but is available only where the
`learning` extra is installed (`torch`, `torchvision`, `ultralytics`, `timm`,
`scikit-learn`), in the API and in both workers:

```bash
uv sync --extra dev --extra consensus --extra learning
```

### Settings

A `split` project requires `max_acquisition_iterations`. With
`active_learning`, `learning_solution`, `learning_configuration`,
`evaluation_metric`, `evaluation_interval` (K), and `metric_target` receive
defaults when omitted, and `PATCH /projects/{id}` changes them for the next
run. `GET /capabilities` lists the solutions and the metrics of each task.
`DADA_LEARNING_TIMEOUT_SECONDS` (default 86400) bounds one run; the relay
fails a run that reports nothing within it.

### Iterations

| Method | Route | Purpose |
| --- | --- | --- |
| `GET` | `/projects/{id}/iterations` | Iterations, oldest first, plus the current one |
| `GET` | `/projects/{id}/iterations/{iteration_id}` | One iteration with counts, state, stage, and metrics |
| `POST` | `/projects/{id}/iterations/{iteration_id}/close` | Idempotent completion check; `409 iteration_incomplete` while images remain |
| `POST` | `/projects/{id}/iterations/{iteration_id}/retry` | New attempt of a failed iteration over the same snapshots (`manage_learning`) |
| `GET` | `/projects/{id}/statistics` | Progress and every target-model evaluation |

A failed run stays failed until a manager retries it; nothing is retried
automatically. The project becomes `completed` with `completion_reason`
`max_iterations`, `metric_target`, or `pool_exhausted`.

### Object targets

Model-guided detection and segmentation choose object targets, not whole
images. Each target is one batch item with the proposed box or polygon and a
context region around it; the annotator answers only that object, with one
object or an empty document meaning "no object here". The answered image
stays in the pool, marked `PARTIALLY_LABELED` in later manifests with every
answered region as a queried ROI (`CONFIRMED_OBJECT` or
`EXPLICIT_HARD_NEGATIVE`). In consensus mode the answers to a target form its
single candidate; the proposed geometry is never a vote. Classification and
random acquisition keep whole images.

### DADA

`dada_api/active_learning/dada_al/` implements the DADA specification: proxy
training, a two-tier subpool, pre-NMS or TTA uncertainty, PCA and k-means
quotas, and region-aware training of partially labeled images. When an
evaluation is due, it trains and measures the target model first and keeps
it under `<media root>/<project>/learning/assistance/` for assisted
annotation; pretrained checkpoints are downloaded under
`learning/state/dada/weights/`.

## Assisted annotation (Phase 7)

`POST /api/v1/inference/sam-predict` takes `project_id`, `assignment_id`, an
optional `request_id`, and one point or box prompt in canonical pixels. Only
the annotator who owns the open assignment may ask, and only in detection and
segmentation projects. The project's last evaluated target model answers on
the `assistance` queue within `DADA_ASSISTANCE_TIMEOUT_SECONDS` (default 30):
a box picks the instance that overlaps it most, a point the most confident
instance that contains it. The answer is a `suggestion` with a typed geometry
or `no_suggestion`; nothing is saved. A project with no compatible target
model answers `409 assistance_unavailable`; a timeout or worker failure
answers `503` and leaves the draft untouched.

## Dataset export (Phase 7)

`GET /api/v1/projects/{id}/export?format=coco|yolo|csv` streams a ZIP of the
current accepted resolutions; owners and managers only (`manage_learning`).
Detection and segmentation take `coco` (the default) or `yolo`, classification
takes `csv`. The archive is written while it is sent, so memory stays bounded
by one image block, and nothing is kept on the server afterwards.

| Path | Content |
| --- | --- |
| `images/<split>/` | The display copies, under their relative paths; an HEIC/HEIF source gains `.webp` |
| `annotations/<split>.json` | COCO, with `display_order` as `category_id` and the resolution of every annotation |
| `labels/<split>/`, `data.yaml` | YOLO, normalized; a segmentation line keeps the largest ring |
| `annotations/<split>.csv` | Classification: path and one 0/1 column per class |
| `provenance.json` | Source digest, rendition, size, annotation status, queried regions, and resolution versions of every image |

Splits are `train`, `val`, and `test`, or `all` for a `single_batch` project.
Unresolved, raw, imported, and proposed annotations never enter the archive.

## Quality statistics (Phase 7)

`GET /api/v1/projects/{id}/quality` reports, for owners and managers
(`read_annotator_performance`), the review rate, the resolution rate, and the
median first-round agreement of each consensus metric. Nothing is shown below
30 resolved items, and a median of fewer than 5 candidates stays hidden. The
report is computed on read from the batch items, the work items, and the
first-round proposals; it names no one.

## HEIC/HEIF ingestion (Phase 7)

`image/heic` and `image/heif` are accepted. At upload completion the API
decodes the primary image once, with its HEIF orientation applied, and
writes a lossless 8-bit sRGB WebP rendition at
`<media root>/<project>/renders/v1/<source sha256>.webp` before the source is
promoted. The source keeps its digest; its recorded width and height are the
rendition's. The signed content route serves the rendition as `image/webp`.
A local `.env` copied from an older example must add both types to
`DADA_SUPPORTED_IMAGE_MEDIA_TYPES`.
