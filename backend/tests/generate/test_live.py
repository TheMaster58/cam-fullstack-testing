"""The seeded pipeline with the real Copilot and the local GitLab: uv run pytest -m live tests/generate

It uses the login of the Copilot CLI, takes several minutes and costs a few requests. The agents have no
browser here, because Playwright MCP is only installed in the worker's image.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import patch

import cam
import pytest

from app import poller
from app.scripts import local_gitlab
from app.scripts.seed import seed
from tests.configuration.conftest import wrapper_on_path
from tests.conftest import Serve
from tests.execute.conftest import World, sut
from tests.fixtures.sut import Sut
from tests.generate.conftest import Studio
from tests.generate.test_smoke_gitlab import git_host, gitlab_admin, gitlab_project

__all__ = ["git_host", "gitlab_admin", "gitlab_project", "sut", "wrapper_on_path"]
SPEC = """
Test only two things, as API scenarios in one feature:
1. GET /public answers 200, also without a token.
2. POST /orders with {"sku": "ABC-1", "quantity": 0} is refused, because an order needs at least one piece.
"""


class OwnLogin(cam.Runtime):
    """The user in this test is made up, so Copilot uses the login of its command line."""

    async def run_step(self, *args: Any, **options: Any) -> cam.StepResult:
        return await super().run_step(*args, **options | {"token_provider": None})


@pytest.mark.live
async def test_agents_write_a_passing_feature(
    studio: Studio,
    sut: Sut,
    serve: Serve,
    node_modules: Path,
    wrapper_on_path: None,
    gitlab_admin: local_gitlab.Admin,
    gitlab_project: local_gitlab.Project,
) -> None:
    await studio.secret(value="sut-secret")
    login = {"token_url": f"{sut.url}/idp/token", "client_id": "cft", "auth_secret": "ORDERS_SECRET"}
    await studio.settings({"base_url": f"{sut.url}/api", "auth_type": "client_credentials", **login})
    async with studio.db.begin() as session:
        await seed(session)
    [pipeline] = [p for p in await studio.ok("GET", "/pipelines") if p["name"] == "bdd-test-writer"]
    studio.suite_row = await studio.suite(name="Orders", pipeline_id=pipeline["id"], spec=SPEC)
    studio.sdk = None  # the real one
    host: Any = studio.host
    await host.ensure_settings()

    async def in_review(run_id: int, position: int) -> Any:
        async with asyncio.timeout(420):
            while (step := (await studio.steps(run_id))[position - 1]).status != "in_review":
                assert step.status != "failed", step.error
                await asyncio.sleep(1)
        print(f"\n=== {step.agent_name}: {step.changed_files}\n{step.output_md}")
        return step

    stop = asyncio.Event()
    async with serve() as url:
        with patch.object(cam, "Runtime", OwnLogin):
            async with studio.worker(internal_api_url=url), World.worker(studio, internal_api_url=url):
                polling = asyncio.create_task(
                    poller.serve(studio.db, studio.app.state.redis, host, stop, interval_s=2)
                )
                run_id = await studio.generate("")
                for position in (1, 2, 3):
                    step = await in_review(run_id, position)
                    mr = await host.get_mr(step.mr_iid)
                    if position == 2:  # in the app
                        await studio.ok("POST", f"/steps/{step.id}/merge", {"head_sha": mr.sha})
                    else:  # in GitLab
                        path = f"/projects/{gitlab_project.id}/merge_requests/{mr.iid}/merge"
                        await asyncio.to_thread(gitlab_admin.call, "PUT", path)
                async with asyncio.timeout(60):
                    while (await studio.run(run_id)).status != "completed":  # noqa: ASYNC110
                        await asyncio.sleep(0.5)
                stop.set()
                await polling
                last = (await studio.steps(run_id))[-1]
                tests = await studio.finished(await studio.start(studio.suite_row, ref=last.merge_sha), 120)
    assert tests["status"] == "passed", tests
    assert tests["totals"]["passed"] >= 2
    assert [s.reviewed_via for s in await studio.steps(run_id)] == ["gitlab", "app", "gitlab"]
    text = "\n".join(value for name, value in (await studio.content()).items() if name.endswith(".feature"))
    assert "/public" in text and "/orders" in text
    assert "sut-secret" not in str(await studio.content())
