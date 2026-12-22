from __future__ import annotations

import asyncio
import shutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from textwrap import dedent, indent
from typing import Any

import httpx
import pytest

from app.execute import Executor
from app.git_host.fake import FakeGitHost
from app.git_host.repo import ArtifactsRepo, Identity
from app.jobs import Work
from app.models import JobKind, Role
from app.worker import Timings, run_worker
from tests.conftest import AddUser
from tests.fixtures.sut import Sut, run_sut
from tests.setup.conftest import Setup

TEMPLATE = Path(__file__).parents[2] / "artifacts_template"
FAST = Timings(poll_s=0.05, beat_s=0.2, lost_after_s=30, cancel_grace_s=25, shutdown_grace_s=15)


class World(Setup):
    """An app whose GitLab is a folder, with the product `orders` in one environment."""

    def __init__(self, client: httpx.AsyncClient, app: Any, folder: Path) -> None:
        super().__init__(client)
        self.app, self.folder = app, folder
        self.files: dict[str, str] = {}

    async def create(self, host: FakeGitHost) -> None:
        self.host = host
        self.repo = ArtifactsRepo(
            self.folder / "writer", host.remote, identity=Identity("Ada", "ada@example.test")
        )
        await self.repo.prepare()
        ignore = shutil.ignore_patterns("node_modules", "test-results", ".*-gen")
        first = self.folder / "first"
        shutil.copytree(TEMPLATE, first, ignore=ignore)
        await self.repo.push_first_commit(first, "main", "Add the Playwright project")
        self.product_row = await self.product("orders")
        self.qa = await self.environment("qa")
        self.api = await self.service(self.product_row)
        await self.settings({"base_url": "http://localhost:9/api"})

    async def settings(self, values: dict[str, Any], service: Any = None, environment: Any = None) -> None:
        await self.ok("PUT", self.cell(service or self.api, environment or self.qa), values)

    async def push(self, files: dict[str, str], branch: str = "main", start: str = "main") -> str:
        path = self.folder / f"push-{len(list(self.folder.iterdir()))}"
        async with self.repo.worktree(path, start, branch) as tree:
            for name, text in files.items():
                file = path / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(text, "utf-8", newline="\n")
            sha = await tree.commit("Change the tests")
            await tree.push()
        await self.repo.fetch()
        assert sha
        return sha

    async def feature(self, scenarios: str, *, tags: str = "@api", steps: str = "", **where: Any) -> str:
        body = indent(dedent(scenarios), "  ")
        files = {"products/orders/features/all.feature": f"{tags}\nFeature: Orders\n{body}\n"}
        if steps:
            head = 'import { test } from "@playwright/test";\n'
            head += 'import { Given } from "../../../common/fixtures.ts";\n'
            files["products/orders/steps/all.steps.ts"] = head + dedent(steps)
        return await self.push(files, **where)

    async def suite(self, **values: Any) -> Any:
        body = {"product_id": self.product_row["id"], "name": "All", "kind": "api"} | values
        return await self.ok("POST", "/suites", body)

    async def start(self, suite: Any, **values: Any) -> Any:
        body = {"environment_id": self.qa["id"]} | values
        return await self.ok("POST", f"/suites/{suite['id']}/runs", body)

    async def finished(self, run: Any, timeout_s: float = 60) -> Any:
        async with asyncio.timeout(timeout_s):
            while True:
                row = await self.ok("GET", f"/runs/{run['id']}")
                if row["status"] not in ("queued", "running"):
                    return row
                await asyncio.sleep(0.1)

    async def results(self, run: Any) -> dict[str, Any]:
        rows = await self.ok("GET", f"/runs/{run['id']}/results")
        return {row["scenario_name"]: row for row in rows}

    async def events(self, run: Any) -> list[tuple[str, dict[str, Any]]]:
        import json

        text = (await self.client.get(f"/api/runs/{run['id']}/events")).text
        data = [line[6:] for line in text.splitlines() if line.startswith("data: ")]
        return [(e["type"], e["payload"]) for e in map(json.loads, data) if e]

    @asynccontextmanager
    async def worker(self, concurrency: int = 2, **changes: Any) -> AsyncIterator[Executor]:
        state = self.app.state
        settings = state.settings.model_copy(update=changes)
        async with httpx.AsyncClient() as http:
            executor = Executor(settings, state.db, state.redis, self.host, http)
            stop = asyncio.Event()
            work = {JobKind.execute: Work(executor.handle)}
            task = asyncio.create_task(run_worker(state.db, state.redis, work, concurrency, stop, FAST))
            try:
                yield executor
            finally:
                stop.set()
                await asyncio.wait_for(task, 40)


@pytest.fixture
async def world(app: Any, user: AddUser, git_host: FakeGitHost, tmp_path: Path) -> World:
    world = World(await user(Role.admin), app, tmp_path)
    await world.create(git_host)
    return world


@pytest.fixture
def sut() -> Any:
    with run_sut() as sut:
        yield sut


__all__ = ["Sut"]
