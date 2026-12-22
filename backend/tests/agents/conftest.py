from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from uuid import UUID

import cam
import httpx
import pytest

from app.agent_workspace import prepare
from app.git_host.fake import FakeGitHost
from app.models import Role
from app.tools import Kit, RunExtras
from tests.conftest import AddUser
from tests.execute.conftest import World, sut

__all__ = ["sut"]


class Step(World):
    """What an agent's step has: a working folder, the product's services, and the tools."""

    extras: RunExtras
    run_id = 7

    async def begin(self, **kit: Any) -> RunExtras:
        """Kept until the next call. Changes to the services come before it."""
        folder = self.folder / f"step-{len(list(self.folder.glob('step-*')))}"
        self.work = folder / "work"
        await self.repo.fetch()
        async with self.repo.worktree(self.folder / f"tree-{folder.name}", "main") as tree:
            import shutil

            shutil.copytree(tree.path, self.work, ignore=shutil.ignore_patterns(".git"))
        self.output = self.work / "products/orders/runs/r7/02-bdd-writer"
        self.output.mkdir(parents=True)
        state = self.app.state
        values = {
            "settings": state.settings,
            "db": state.db,
            "secrets": state.secrets,
            "tokens": state.tokens,
            "run_keys": state.run_keys,
            "http": state.services_http,
        } | kit
        self.extras = await prepare(
            Kit(**values),
            run_id=self.run_id,
            step_id=None,
            product_id=UUID(self.product_row["id"]),
            environment_id=UUID(self.qa["id"]),
            workdir=self.work,
            private_dir=folder / "private",
            output_dir=self.output,
            cancel=asyncio.Event(),
        )
        return self.extras

    def write(self, path: str, text: str) -> Path:
        file = self.work / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, "utf-8", newline="\n")
        return file

    async def call(self, tool: str, *, cancel: asyncio.Event | None = None, **params: Any) -> str:
        """Like an agent does. The answer is what the agent gets to see."""
        self.emitted: list[tuple[str, dict[str, Any]]] = []

        async def emit(type: str, data: dict[str, Any]) -> None:
            self.emitted.append((type, data))

        context = cam.RunContext(
            "7", 2, "bdd-writer", self.work, self.extras, emit, cancel or asyncio.Event()
        )
        bound = cam.registry.get(tool).bind(context)
        return await bound(bound.params_model.model_validate(params))


@pytest.fixture
async def step(app: Any, user: AddUser, git_host: FakeGitHost, tmp_path: Path) -> Step:
    step = Step(await user(Role.admin), app, tmp_path)
    await step.create(git_host)
    return step


@pytest.fixture
async def http() -> Any:
    async with httpx.AsyncClient() as client:
        yield client
