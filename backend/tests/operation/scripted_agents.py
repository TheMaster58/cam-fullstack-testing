"""Runs in the container of test_restarts.py: the real worker, but instead of Copilot a script answers."""

import asyncio
import functools
import runpy
from typing import Any

import cam
from cam.testing import FakeRun, FakeSdkClient


async def planner(run: FakeRun) -> str:
    for _ in range(40):  # 10 seconds, in which the containers are restarted
        run.emit("message.delta", {"text": "Thinking. "})
        await asyncio.sleep(0.25)
    run.write_file("products/orders/plan.md", run.prompt)
    return "The plan is ready"


class Copilot(FakeSdkClient):
    async def run(self, *args: Any, **options: Any) -> str:
        self.script(planner)
        return await super().run(*args, **options)


cam.Runtime = functools.partial(cam.Runtime, sdk=Copilot())  # type: ignore
runpy.run_module("app.worker", run_name="__main__", alter_sys=True)
