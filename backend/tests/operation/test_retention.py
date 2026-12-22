from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from app import retention
from app.models import RunEvent, RunStatus
from tests.execute.conftest import World
from tests.operation.conftest import AddRun


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    path = tmp_path / "artifacts"
    path.mkdir()
    return path


def report(folder: Path, name: Any) -> Path:
    (folder / str(name) / "html").mkdir(parents=True)
    (folder / str(name) / "html/index.html").write_text("report")
    return folder / str(name)


async def test_old_reports_are_deleted_but_results_stay(world: World, add_run: AddRun, folder: Path) -> None:
    suite = await world.suite()
    old = await add_run(suite, {"A": "passed"}, days_ago=31)
    new = await add_run(suite, {"A": "passed"}, days_ago=29)
    active = await add_run(suite, days_ago=50, status=RunStatus.running)
    gone, *kept = [report(folder, name) for name in (old, new, active, 999_999, "notes")]
    await retention.clean_up(world.app.state.db, folder, artifact_days=30)
    assert not gone.exists()
    assert all(path.exists() for path in kept)  # also what does not belong to a run that we know
    assert len(await world.ok("GET", f"/runs/{old}/results")) == 1


async def test_old_events_are_deleted_but_not_the_states(world: World, add_run: AddRun, folder: Path) -> None:
    suite = await world.suite()
    events = ("log", "message", "run.passed")
    old = await add_run(suite, days_ago=91, events=events)
    new = await add_run(suite, days_ago=89, events=events)
    active = await add_run(suite, days_ago=100, status=RunStatus.awaiting_review, events=events)
    await retention.clean_up(world.app.state.db, folder, artifact_days=30)
    async with world.app.state.db.session() as session:
        rows = (await session.execute(select(RunEvent.run_id, RunEvent.type))).all()
    left = {id: [type for run, type in rows if run == id] for id in (old, new, active)}
    assert left == {old: ["run.passed"], new: list(events), active: list(events)}


async def test_without_a_folder(world: World, tmp_path: Path) -> None:
    await retention.clean_up(world.app.state.db, tmp_path / "missing", artifact_days=30)


async def test_it_goes_on_after_a_problem(
    world: World, folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rounds = 0

    async def broken(*_: object, **__: object) -> None:
        nonlocal rounds
        rounds += 1
        raise OSError("disk")

    monkeypatch.setattr(retention, "clean_up", broken)
    stop = asyncio.Event()
    task = asyncio.create_task(
        retention.serve(world.app.state.db, folder, stop, artifact_days=30, interval_s=0.01)
    )
    async with asyncio.timeout(5):
        while rounds < 3:  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    stop.set()
    await asyncio.wait_for(task, 5)
