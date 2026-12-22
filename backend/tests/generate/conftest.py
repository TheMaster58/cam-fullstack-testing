from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import cam
import httpx
import pytest
from cam.testing import FakeSdkClient
from sqlalchemy import select, update

from app import orchestrator
from app.generate import Generator
from app.git_host.fake import FakeGitHost
from app.models import JobKind, Role, Run, RunEvent, RunStep, User
from app.reviews import request_rerun
from app.worker import run_worker
from tests.conftest import AddUser
from tests.execute.conftest import FAST, World

AGENTS = ("planner", "writer", "reviewer")


class Studio(World):
    """A product with a pipeline of agents, whose answers are scripted."""

    async def begin(self, *approvals: bool) -> None:
        """One step per value: does it need an approval? A second call changes the pipeline."""
        steps = []
        for name, approval in zip(AGENTS, approvals, strict=False):
            if name not in self.agents:
                prompt = await self.ok("POST", "/prompts", {"name": name, "content": f"You are the {name}."})
                body = {"name": name, "prompt_id": prompt["id"]}
                body["tools"] = [{"kind": "custom", "name": "run_playwright"}]
                self.agents[name] = await self.ok("POST", "/agents", body)
            step = {"name": name.title(), "agent_id": self.agents[name]["id"], "requires_approval": approval}
            steps.append(step)
        self.pipeline = await self.ok("POST", "/pipelines", {"name": "bdd", "steps": steps})
        self.suite_row = await self.suite(
            name="Orders: Smoke!", pipeline_id=self.pipeline["id"], spec="Test the orders."
        )

    async def another_suite(self) -> None:
        """For a second run at the same time, because a suite can only have one."""
        self.suite_row = await self.suite(name="More", pipeline_id=self.pipeline["id"], spec="Test more.")

    async def generate(self, instructions: str = "Only GET.", **values: Any) -> int:
        body = {"environment_id": self.qa["id"], "instructions": instructions} | values
        run = await self.ok("POST", f"/suites/{self.suite_row['id']}/generate", body)
        return int(run["id"])

    async def with_secret(self) -> None:
        await self.secret()
        values = {"base_url": "http://localhost:9/api", "auth_type": "static_bearer"}
        await self.settings(values | {"auth_secret": "ORDERS_SECRET"})

    @property
    def db(self) -> Any:
        return self.app.state.db

    async def run(self, run_id: int) -> Run:
        async with self.db.session() as session:
            return await session.get_one(Run, run_id)  # type: ignore[no-any-return]

    async def steps(self, run_id: int) -> list[RunStep]:
        async with self.db.session() as session:
            query = select(RunStep).where(RunStep.run_id == run_id).order_by(RunStep.position)
            return list(await session.scalars(query))

    async def statuses(self, run_id: int) -> tuple[str, list[str]]:
        return str((await self.run(run_id)).status), [str(s.status) for s in await self.steps(run_id)]

    async def stored(self, run_id: int) -> list[RunEvent]:
        async with self.db.session() as session:
            query = select(RunEvent).where(RunEvent.run_id == run_id).order_by(RunEvent.id)
            return list(await session.scalars(query))

    async def settled(self, run_id: int, timeout_s: float = 60) -> Run:
        async with asyncio.timeout(timeout_s):
            while (run := await self.run(run_id)).status in ("queued", "running"):  # noqa: ASYNC110
                await asyncio.sleep(0.05)
        return run

    async def merge(self, step: RunStep, *, via: Any = "gitlab", reviewer: str | None = None) -> bool:
        assert step.mr_iid
        mr = await self.host.merge(step.mr_iid, "Merge", (await self.host.get_mr(step.mr_iid)).sha)
        async with self.db.begin() as session:
            return await orchestrator.on_mr_state(session, mr, via=via, reviewer=reviewer)

    async def rerun(self, step: RunStep, feedback: str | None = None, *, fresh: bool = False) -> None:
        async with self.db.session() as session:
            user = await session.scalar(select(User).limit(1))
        await request_rerun(self.db, self.host, step.id, user, feedback=feedback, fresh=fresh)

    async def review(self, files: dict[str, str] | None = None, *, run_id: int = 0, position: int = 1) -> Any:
        """A step in review, without a worker: its agent has pushed `files`. Returns the step."""
        run_id = run_id or await self.generate()
        step = (await self.steps(run_id))[position - 1]
        async with self.db.begin() as session:
            await orchestrator.step_started(session, step.id)
        await self.repo.fetch()
        sha = await self.push(files or {"products/orders/a.md": "one\n"}, branch=step.branch)
        mr = await self.host.open_mr(step.branch, "main", step.agent_name, "", [])
        done = cam.StepResult(
            position, step.step_name, step.agent_name, "The **plan**", {}, {}, True, None, 5
        )
        async with self.db.begin() as session:
            assert await orchestrator.step_pushed(session, step.id, mr, sha, [done])
        return (await self.steps(run_id))[position - 1]

    async def content(self, ref: str = "main") -> dict[str, str]:
        await self.repo.fetch()
        names = await self.repo.tree(ref, "products/orders")
        return {name: (await self.repo.read(ref, name)).decode() for name in names}

    async def forget_token(self) -> None:
        async with self.db.begin() as session:
            await session.execute(update(User).values(token_ciphertext=None))

    @asynccontextmanager
    async def worker(self, **changes: Any) -> AsyncIterator[Generator]:
        state = self.app.state
        settings = state.settings.model_copy(update=changes)
        async with (
            httpx.AsyncClient() as http,
            cam.Runtime(secrets=state.secrets, sdk=self.sdk) as runtime,
        ):
            self.generator = Generator(settings, self.db, state.redis, self.host, http, runtime)
            stop = asyncio.Event()
            work = {JobKind.generate: self.generator.work}
            task = asyncio.create_task(run_worker(self.db, state.redis, work, 2, stop, FAST))
            try:
                yield self.generator
            finally:
                stop.set()
                await asyncio.wait_for(task, 40)


@pytest.fixture
async def studio(app: Any, user: AddUser, git_host: FakeGitHost, tmp_path: Path) -> Studio:
    studio = Studio(await user(Role.admin, login="ada"), app, tmp_path)
    await studio.create(git_host)
    studio.agents, studio.sdk = {}, FakeSdkClient()
    async with app.state.db.begin() as session:
        await session.execute(update(User).values(token_ciphertext=app.state.cipher.encrypt("gho_of_ada_1")))
    return studio
