from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest

from app import poller
from app.git_host.base import GitHostError
from app.git_host.fake import FakeGitHost


def in_days(days: int) -> date:
    return datetime.now(UTC).date() + timedelta(days=days)


async def one_round(app: Any, host: FakeGitHost) -> None:
    stop = asyncio.Event()
    task = asyncio.create_task(poller.serve(app.state.db, app.state.redis, host, stop, 0.01))
    await asyncio.sleep(0.3)
    stop.set()
    await asyncio.wait_for(task, 5)


@pytest.fixture(autouse=True)
async def forget(app: Any) -> None:
    await app.state.redis.delete("gitlab:problem", "gitlab:token-expires")


@pytest.mark.parametrize(("days", "status"), [(15, "ok"), (14, "warning"), (0, "warning"), (-1, "warning")])
async def test_a_token_that_expires_soon(
    app: Any, client: httpx.AsyncClient, git_host: FakeGitHost, days: int, status: str
) -> None:
    git_host.expires = in_days(days)
    await one_round(app, git_host)
    response = await client.get("/api/health")
    health = response.json()
    assert (response.status_code, health["status"], health["gitlab"]) == (200, "ok", status)
    assert health["gitlab_token_expires"] == in_days(days).isoformat()
    if status == "warning":
        assert (
            "access token" in health["gitlab_problem"]
            and in_days(days).isoformat() in health["gitlab_problem"]
        )


async def test_a_token_that_never_expires(app: Any, client: httpx.AsyncClient, git_host: FakeGitHost) -> None:
    await app.state.redis.set("gitlab:token-expires", in_days(3).isoformat())  # the token before
    await one_round(app, git_host)
    health = (await client.get("/api/health")).json()
    assert (health["gitlab"], health["gitlab_token_expires"]) == ("ok", None)


async def test_real_problems_are_more_important(
    app: Any, client: httpx.AsyncClient, git_host: FakeGitHost, monkeypatch: pytest.MonkeyPatch
) -> None:
    git_host.expires = in_days(1)
    await one_round(app, git_host)
    await app.state.redis.set("gitlab:problem", "GitLab cannot be reached")
    health = (await client.get("/api/health")).json()
    assert (health["gitlab"], health["gitlab_problem"]) == ("error", "GitLab cannot be reached")


async def test_not_every_token_may_ask(
    app: Any, client: httpx.AsyncClient, git_host: FakeGitHost, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def refuse() -> date:
        raise GitHostError(404, "not_found", "GitLab does not have this")

    monkeypatch.setattr(git_host, "token_expires", refuse)
    await one_round(app, git_host)
    assert (await client.get("/api/health")).json()["gitlab"] == "ok"
