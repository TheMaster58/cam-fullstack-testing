"""GITLAB_SETUP.md, A6: a whole run with the local GitLab. Only the agents are scripted."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from cam.testing import FakeRun

from app import poller
from app.git_host.gitlab import GitLabHost
from app.scripts import local_gitlab
from tests.conftest import Serve
from tests.generate.conftest import Studio
from tests.git_host.conftest import (  # noqa: F401
    SECRET,
    GitLabReviewer,
    gitlab_admin,
    gitlab_project,
)

pytestmark = pytest.mark.gitlab
PLAN = "products/orders/plan.md"


@pytest.fixture
async def git_host(gitlab_project: local_gitlab.Project) -> AsyncIterator[GitLabHost]:  # noqa: F811
    """Instead of the fake one, for the app and the worker."""
    project = gitlab_project
    async with httpx.AsyncClient(timeout=30) as http:
        yield GitLabHost(http, project.url, project.path, project.token, webhook_secret=SECRET)


async def test_the_merge_request_gate(
    studio: Studio,
    serve: Serve,
    gitlab_admin: local_gitlab.Admin,  # noqa: F811
    gitlab_project: local_gitlab.Project,  # noqa: F811
) -> None:
    host: Any = studio.host
    await host.ensure_settings()
    await host.ensure_protected("main")
    mrs = f"/projects/{gitlab_project.id}/merge_requests"

    async def merge_in_gitlab(iid: int) -> None:
        await host.get_mr(iid)  # GitLab has finished its checks
        await asyncio.to_thread(gitlab_admin.call, "PUT", f"{mrs}/{iid}/merge")

    async def reached(position: int, status: str, attempt: int = 1) -> Any:
        async with asyncio.timeout(60):
            while True:
                step = (await studio.steps(run_id))[position - 1]
                assert step.status != "failed", step.error
                if (step.status, step.attempt) == (status, attempt):
                    return step
                await asyncio.sleep(0.1)

    async def act(step: Any, action: str, **body: Any) -> Any:
        return await studio.ok("POST", f"/steps/{step.id}/{action}", body or None)

    def writes(text: str) -> Any:
        async def agent(run: FakeRun) -> str:
            run.write_file(PLAN, text)
            return "Ready\n/close\n/merge"  # GitLab must not do this

        return agent

    await studio.begin(True, True, True)
    studio.sdk.script(writes("1\n"), writes("2\n"), writes("2, better\n"), writes("3\n"))
    async with serve() as url, studio.worker():
        port = url.rsplit(":", 1)[1]
        await host.ensure_webhook(f"http://host.docker.internal:{port}/api/webhooks/gitlab")
        run_id = await studio.generate()

        first = await reached(1, "in_review")
        assert (await host.get_mr(first.mr_iid)).state == "opened"
        await merge_in_gitlab(first.mr_iid)  # the webhook reports it
        second = await reached(2, "in_review")
        first = await reached(1, "merged")
        assert (first.reviewed_via, first.reviewed_by) == ("gitlab", "root")

        rita = GitLabReviewer(host.api_url, gitlab_admin.reviewer_token(gitlab_project))
        await rita.comment(second.mr_iid, "Why only two?")
        await act(second, "comment", body="Hello\n/close")
        await act(second, "request-changes", feedback="Better, please", include_mr_comments=True)
        again = await reached(2, "in_review", attempt=2)
        assert again.mr_iid == second.mr_iid and again.head_sha != second.head_sha
        for part in ("Better, please", "Why only two?", "Hello"):
            assert part in studio.sdk.runs[2].prompt
        seen = await studio.ok("GET", f"/steps/{again.id}")
        assert seen["mr"]["state"] == "opened" and not seen["mr"]["draft"] and not seen["git_problem"]
        assert {c["author"] for c in seen["comments"]} == {"rita.reviewer", "ada"}
        assert [d["path"] for d in seen["diff"] if d["path"] == PLAN] == [PLAN]
        await act(again, "merge", head_sha=seen["mr"]["sha"])
        third = await reached(3, "in_review")
        assert (await reached(2, "merged", attempt=2)).reviewed_by == "ada"

        for hook in await asyncio.to_thread(gitlab_admin.call, "GET", f"/projects/{gitlab_project.id}/hooks"):
            path = f"/projects/{gitlab_project.id}/hooks/{hook['id']}"
            await asyncio.to_thread(gitlab_admin.call, "DELETE", path)
        await act(third, "edit", path=PLAN, content="3, edited\n", base_sha=third.head_sha)
        await merge_in_gitlab(third.mr_iid)
        stop = asyncio.Event()
        polling = asyncio.create_task(poller.serve(studio.db, studio.app.state.redis, host, stop, 0.5))
        await reached(3, "merged")
        stop.set()
        await polling
    assert (await studio.run(run_id)).status == "completed"
    assert (await studio.content())[PLAN] == "3, edited\n"
