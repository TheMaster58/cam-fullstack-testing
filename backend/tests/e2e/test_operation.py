"""Notifications, trends and the audit log in the browser."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.models import RunStatus
from tests.conftest import Serve
from tests.e2e.journeys import add_pages, run_journey
from tests.execute.conftest import World
from tests.operation.conftest import AddRun, add_run

__all__ = ["add_run"]
pytestmark = pytest.mark.browser


async def test_what_has_happened(
    world: World,
    add_run: AddRun,
    serve: Serve,
    pages: Path,
    node_modules: Path,
    tmp_path: Path,
) -> None:
    suite = await world.suite()
    for days_ago in (25, 21, 14, 13, 6, 3, 0):
        good = 40 - days_ago
        results = {f"Order {n}": ("passed" if n < good else "failed", 100 * n) for n in range(40)}
        status = RunStatus.passed if days_ago == 0 else RunStatus.failed
        event = f"run.{status}"
        await add_run(
            suite, results | {"Pay": ("flaky", 9000)}, days_ago=days_ago, status=status, events=(event,)
        )
    add_pages(world.app, pages)
    report = await run_journey("operation.mjs", world, serve, node_modules, tmp_path)
    assert report == {"problems": []}
