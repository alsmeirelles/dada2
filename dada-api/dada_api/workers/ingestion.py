"""PostgreSQL-backed upload queue and bounded image verification workers."""

import asyncio
import logging
from collections.abc import AsyncIterator, Iterator, Sequence
from concurrent.futures import Executor, ProcessPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass
from multiprocessing import get_context
from typing import TypeVar

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from dada_api.core.config import get_settings
from dada_api.core.errors import ApiError
from dada_api.db.session import close_database, engine
from dada_api.models.media import ContentObject, Media
from dada_api.models.project import Project
from dada_api.models.upload import (
    UploadDisposition,
    UploadItem,
    UploadSession,
    UploadStatus,
)
from dada_api.models.user import User
from dada_api.services import datasets, ingestion, storage

logger = logging.getLogger(__name__)
# One active upload per database, with a bounded pool for its image work.
QUEUE_LOCK = 0x44414441494E4745
VERIFY_BATCH_SIZE = 32
REGISTER_BATCH_SIZE = 1000
Digest = tuple[str, int]
T = TypeVar("T")


@dataclass(frozen=True)
class FileWork:
    upload_id: str
    project_id: str
    item_id: str
    client_file_id: str
    media_type: str
    sha256: str
    size_bytes: int


def verify_file(work: FileWork) -> tuple[int, int] | dict:
    """Verify one immutable file in a child process."""
    upload = UploadSession(id=work.upload_id, project_id=work.project_id)
    item = UploadItem(
        id=work.item_id,
        client_file_id=work.client_file_id,
        media_type=work.media_type,
        sha256=work.sha256,
        size_bytes=work.size_bytes,
    )
    key = storage.media_storage_key(work.project_id, work.sha256)
    try:
        return ingestion.verify_and_promote(upload, item, key)
    except ApiError as error:
        return {"code": error.code, "message": error.message, "details": error.details}
    except (OSError, ValueError) as error:
        logger.warning("Could not process upload item %s: %s", work.item_id, error)
        return {
            "code": "image_processing_failed",
            "message": "The API could not read or store an image.",
            "details": {"client_file_id": work.client_file_id},
        }


def batches(rows: Sequence[T], size: int) -> Iterator[Sequence[T]]:
    for start in range(0, len(rows), size):
        yield rows[start : start + size]


async def existing_content(
    session: AsyncSession, project_id: str, digests: list[str]
) -> dict[Digest, str]:
    found = {}
    for batch in batches(digests, REGISTER_BATCH_SIZE):
        rows = await session.execute(
            select(
                ContentObject.sha256, ContentObject.size_bytes, ContentObject.id
            ).where(
                ContentObject.project_id == project_id, ContentObject.sha256.in_(batch)
            )
        )
        found.update({(digest, size): content_id for digest, size, content_id in rows})
    return found


async def register_media(
    session: AsyncSession,
    upload: UploadSession,
    groups: dict[Digest, list[UploadItem]],
    content_ids: dict[Digest, str],
) -> None:
    """Publish the verified content and paths together with the final status."""
    project = await session.get(Project, upload.project_id, with_for_update=True)
    if project is None:
        raise RuntimeError("Queued upload has no project")

    content_rows = [
        {
            "project_id": project.id,
            "sha256": digest,
            "size_bytes": size,
            "media_type": items[0].media_type,
            "width": items[0].verified_width,
            "height": items[0].verified_height,
            "storage_key": storage.media_storage_key(project.id, digest),
        }
        for (digest, size), items in groups.items()
        if (digest, size) not in content_ids
    ]
    for batch in batches(content_rows, REGISTER_BATCH_SIZE):
        statement = insert(ContentObject).values(list(batch))
        result = await session.execute(
            statement.returning(
                ContentObject.sha256, ContentObject.size_bytes, ContentObject.id
            )
        )
        content_ids.update(
            {(digest, size): content_id for digest, size, content_id in result}
        )

    media_rows = [
        {
            "project_id": project.id,
            "relative_path": item.relative_path,
            "content_object_id": content_ids[key],
        }
        for key, items in groups.items()
        for item in items
    ]
    added_media = False
    for batch in batches(media_rows, REGISTER_BATCH_SIZE):
        statement = insert(Media).values(list(batch))
        result = await session.execute(
            statement.on_conflict_do_nothing(
                constraint="uq_media_relative_path"
            ).returning(Media.id)
        )
        added_media |= bool(result.first())

    if added_media:
        actor = (
            await session.get(User, upload.processing_actor_id)
            if upload.processing_actor_id is not None
            else None
        )
        await datasets.reset_if_prepared(session, actor, project, "media_changed")
    upload.status = UploadStatus.completed
    await session.commit()


async def process_upload(
    session: AsyncSession, upload: UploadSession, pool: Executor
) -> None:
    """Resume an upload from its committed file checkpoints."""
    groups: dict[Digest, list[UploadItem]] = {}
    for item in await ingestion.list_items(session, upload):
        if item.disposition != UploadDisposition.rejected:
            groups.setdefault((item.sha256, item.size_bytes), []).append(item)

    content_ids = await existing_content(
        session, upload.project_id, list({digest for digest, _ in groups})
    )
    pending = []
    verified = 0
    for key, items in groups.items():
        item = items[0]
        if key in content_ids or item.verified_width is not None:
            verified += len(items)
        else:
            pending.append(item)

    # Expensive HEIC conversions go first so cheap files can fill spare slots.
    pending.sort(key=lambda item: item.media_type not in storage.HEIF_MEDIA_TYPES)
    upload.verified_files = verified
    await session.commit()

    loop = asyncio.get_running_loop()

    async def verify(item: UploadItem) -> tuple[UploadItem, tuple[int, int] | dict]:
        work = FileWork(
            upload.id,
            upload.project_id,
            item.id,
            item.client_file_id,
            item.media_type,
            item.sha256,
            item.size_bytes,
        )
        return item, await loop.run_in_executor(pool, verify_file, work)

    for batch in batches(pending, VERIFY_BATCH_SIZE):
        jobs = [asyncio.create_task(verify(item)) for item in batch]
        error = None
        try:
            for job in asyncio.as_completed(jobs):
                item, result = await job
                if isinstance(result, dict):
                    error = error or result
                    continue
                item.verified_width, item.verified_height = result
                upload.verified_files += len(groups[(item.sha256, item.size_bytes)])
                if item.media_type in storage.HEIF_MEDIA_TYPES:
                    await session.commit()
        finally:
            # Do not release the database claim while child processes still write.
            await asyncio.gather(*jobs, return_exceptions=True)
        if error is not None:
            upload.status = UploadStatus.failed
            upload.error = error
        await session.commit()
        if error is not None:
            return

    await register_media(session, upload, groups, content_ids)
    await asyncio.to_thread(ingestion.purge_parts, upload.id)


@asynccontextmanager
async def claim(connection: AsyncConnection, key: int) -> AsyncIterator[bool]:
    """Hold an advisory lock across the job's checkpoint transactions."""
    claimed = await connection.scalar(select(func.pg_try_advisory_lock(key)))
    try:
        await connection.commit()
        yield bool(claimed)
    finally:
        if claimed:
            try:
                await connection.rollback()
                await connection.execute(select(func.pg_advisory_unlock(key)))
                await connection.commit()
            except BaseException:
                await connection.invalidate()
                raise


async def run_next_upload(pool: Executor) -> bool:
    """Claim one queued session, releasing the claim on process or DB failure."""
    async with engine.connect() as connection, claim(connection, QUEUE_LOCK) as active:
        if not active:
            return False
        candidate = (
            await connection.execute(
                select(UploadSession.id, UploadSession.project_id)
                .where(
                    UploadSession.status == UploadStatus.processing,
                    UploadSession.total_files.is_not(None),
                )
                .order_by(UploadSession.created_at, UploadSession.id)
                .limit(1)
            )
        ).one_or_none()
        await connection.commit()
        if candidate is None:
            return False

        upload_id, project_id = candidate
        async with claim(connection, ingestion.project_work_key(project_id)) as active:
            if not active:
                return False
            async with AsyncSession(
                bind=connection, expire_on_commit=False, autoflush=False
            ) as session:
                upload = await session.get(UploadSession, upload_id)
                if upload is None or upload.status != UploadStatus.processing:
                    return False
                await process_upload(session, upload, pool)
                return True


async def run_worker() -> None:
    """Poll PostgreSQL for ingestion jobs until interrupted."""
    try:
        with ProcessPoolExecutor(
            max_workers=get_settings().ingestion_workers,
            mp_context=get_context("spawn"),
        ) as pool:
            while True:
                try:
                    if await run_next_upload(pool):
                        continue
                except SQLAlchemyError:
                    logger.exception("Ingestion database operation failed; retrying")
                await asyncio.sleep(2)
    finally:
        await close_database()
