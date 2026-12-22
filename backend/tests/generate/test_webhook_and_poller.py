"""Decisions in GitLab: they arrive by webhook, or the poller finds them."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from app import poller
from app.git_host.base import GitHostError
from app.models import Job
from tests.generate.conftest import Studio

URL = "/api/webhooks/gitlab"


@pytest.fixture
async def step(studio: Studio) -> Any:
    await studio.begin(True, True)
    return await studio.review()


@pytest.fixture
def gitlab(client: httpx.AsyncClient) -> httpx.AsyncClient:
    """Neither a browser nor signed in."""
    del client.headers["Origin"]
    return client


async def send(gitlab: httpx.AsyncClient, studio: Studio, step: Any, action: str) -> int:
    headers, body = studio.host.webhook(step.mr_iid, action)
    return (await gitlab.post(URL, headers=headers, content=body)).status_code


@asynccontextmanager
async def polling(studio: Studio, interval_s: float = 0.05) -> AsyncIterator[None]:
    stop = asyncio.Event()
    task = asyncio.create_task(poller.serve(studio.db, studio.app.state.redis, studio.host, stop, interval_s))
    try:
        yield
    finally:
        stop.set()
        await asyncio.wait_for(task, 5)


async def wait_for(check: Any) -> None:
    async with asyncio.timeout(10):
        while not await check():  # noqa: ASYNC110
            await asyncio.sleep(0.02)


async def test_merged_in_gitlab(studio: Studio, step: Any, gitlab: httpx.AsyncClient) -> None:
    await studio.host.merge(step.mr_iid, "M", step.head_sha)
    assert await send(gitlab, studio, step, "merge") == 204
    assert await studio.statuses(step.run_id) == ("queued", ["merged", "queued"])
    after = (await studio.steps(step.run_id))[0]
    assert (after.reviewed_via, after.reviewed_by) == ("gitlab", "fake")
    assert after.merge_sha == (await studio.host.get_mr(step.mr_iid)).merge_sha


async def test_closed_in_gitlab(studio: Studio, step: Any, gitlab: httpx.AsyncClient) -> None:
    await studio.host.close(step.mr_iid)
    assert await send(gitlab, studio, step, "close") == 204
    assert await studio.statuses(step.run_id) == ("rejected", ["rejected", "cancelled"])


async def test_a_message_proves_nothing(studio: Studio, step: Any, gitlab: httpx.AsyncClient) -> None:
    """GitLab is asked what is true."""
    for action in ("merge", "close", "update"):
        assert await send(gitlab, studio, step, action) == 204
    assert (await studio.statuses(step.run_id))[1] == ["in_review", "waiting"]


async def test_forged(studio: Studio, step: Any, gitlab: httpx.AsyncClient) -> None:
    await studio.host.merge(step.mr_iid, "M", step.head_sha)
    _, body = studio.host.webhook(step.mr_iid, "merge")
    for headers in ({}, {"X-Gitlab-Token": "guess"}):
        assert (await gitlab.post(URL, headers=headers, content=body)).status_code == 401
    assert (await studio.statuses(step.run_id))[1] == ["in_review", "waiting"]


async def test_other_messages(studio: Studio, step: Any, gitlab: httpx.AsyncClient) -> None:
    headers, _ = studio.host.webhook(1, "merge")
    push = json.dumps({"object_kind": "push"})
    assert (await gitlab.post(URL, headers=headers, content=push)).status_code == 204
    headers, body = studio.host.webhook(999, "merge")  # somebody's own merge request
    assert (await gitlab.post(URL, headers=headers, content=body)).status_code == 204
    assert (await gitlab.post(URL, headers=headers, content="nope")).status_code == 400


async def test_webhook_while_gitlab_is_down(
    studio: Studio, step: Any, gitlab: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GitLab turns off webhooks that fail, and the poller will find out anyway."""

    async def down(iid: int) -> Any:
        raise GitHostError(502, "gitlab_failed", "GitLab cannot be reached")

    monkeypatch.setattr(studio.host, "get_mr", down)
    assert await send(gitlab, studio, step, "merge") == 204


async def test_the_poller_finds_it(studio: Studio, step: Any) -> None:
    async with polling(studio):
        await studio.host.merge(step.mr_iid, "M", step.head_sha)

        async def merged() -> bool:
            return (await studio.statuses(step.run_id))[1][0] == "merged"

        await wait_for(merged)
    assert await studio.statuses(step.run_id) == ("queued", ["merged", "queued"])


async def test_everybody_reports_the_same_merge(studio: Studio, step: Any, gitlab: httpx.AsyncClient) -> None:
    await studio.host.merge(step.mr_iid, "M", step.head_sha)
    reports = [send(gitlab, studio, step, "merge") for _ in range(3)]
    checks = [poller.check(studio.db, studio.host) for _ in range(3)]
    await asyncio.gather(*reports, *checks)
    assert await studio.statuses(step.run_id) == ("queued", ["merged", "queued"])
    async with studio.db.session() as session:
        count = await session.scalar(select(func.count()).select_from(Job).where(Job.run_id == step.run_id))
    assert count == 2  # one for each step


async def test_gitlab_down_and_back(
    studio: Studio, step: Any, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def health() -> Any:
        response = await client.get("/api/health")
        assert response.status_code == 200  # the app itself works
        return response.json()

    get_mr, asked = studio.host.get_mr, []

    async def down(iid: int) -> Any:
        asked.append(asyncio.get_running_loop().time())
        raise GitHostError(502, "gitlab_failed", "GitLab cannot be reached")

    await studio.host.merge(step.mr_iid, "M", step.head_sha)
    assert (await health())["gitlab"] == "ok"
    monkeypatch.setattr(studio.host, "get_mr", down)
    async with polling(studio):

        async def tried() -> bool:
            return len(asked) >= 4

        await wait_for(tried)
        assert asked[3] - asked[2] > 1.5 * (asked[1] - asked[0])
        now = await health()
        assert (now["gitlab"], now["gitlab_problem"]) == ("error", "GitLab cannot be reached")
        assert (await studio.statuses(step.run_id))[1] == ["in_review", "waiting"]
        monkeypatch.setattr(studio.host, "get_mr", get_mr)

        async def fine() -> bool:
            return (await health())["gitlab"] == "ok"  # type: ignore[no-any-return]

        await wait_for(fine)
    assert await studio.statuses(step.run_id) == ("queued", ["merged", "queued"])


async def test_one_deleted_merge_request_does_not_stop_the_others(studio: Studio, step: Any) -> None:
    await studio.another_suite()
    other = await studio.review({"products/orders/b.md": "b\n"})
    await studio.host.merge(other.mr_iid, "M", other.head_sha)
    del studio.host.entries[step.mr_iid]
    problem = await poller.check(studio.db, studio.host)
    assert problem and f"!{step.mr_iid}" in problem
    assert (await studio.statuses(other.run_id))[1] == ["merged", "queued"]
