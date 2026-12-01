"""Drive the real worker between the upload HTTP requests in tests."""

from concurrent.futures import ThreadPoolExecutor

import httpx

from dada_api.workers.ingestion import run_next_upload


async def work_one_upload() -> None:
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert await run_next_upload(pool)


async def finish_upload(
    client: httpx.AsyncClient, path: str, *, headers: dict[str, str]
) -> httpx.Response:
    queued = await client.post(path, headers=headers, json={})
    assert queued.status_code == 202, queued.text
    if queued.json()["status"] == "processing":
        await work_one_upload()
    return await client.get(
        path.removesuffix("/complete") + "/progress", headers=headers
    )
