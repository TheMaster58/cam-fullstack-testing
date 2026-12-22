from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import pytest

from app import logs
from app.jobs import JobContext, Work
from app.models import JobKind
from app.worker import run_worker
from tests.execute.conftest import FAST
from tests.jobs.conftest import AddJob, add_job

__all__ = ["add_job"]


def line(message: str, *args: Any, **values: Any) -> Any:
    record = logging.LogRecord("app.x", logging.WARNING, "x.py", 1, message, args, None)
    for name, value in values.items():
        setattr(record, name, value)
    return json.loads(logs.JsonFormatter().format(record))


def test_one_json_object_per_line() -> None:
    entry = line("Hello %s", "Ada\nLovelace")
    assert entry.pop("time").endswith("+00:00")
    assert entry == {"level": "WARNING", "logger": "app.x", "message": "Hello Ada\nLovelace"}


def test_with_the_run_and_the_step() -> None:
    with logs.about(run=7):
        with logs.about(step=2):
            entry = line("x")
        assert (entry["run"], entry["step"]) == (7, 2)
        assert "step" not in line("x")
    assert "run" not in line("x")


def test_errors_come_with_their_traceback() -> None:
    try:
        raise ValueError("broken")
    except ValueError as exc:
        entry = line("x", exc_info=(type(exc), exc, exc.__traceback__))
    assert "ValueError: broken" in entry["error"]


async def test_everything_a_job_logs_has_its_run(app: Any, add_job: AddJob) -> None:
    seen: list[Any] = []

    async def handle(ctx: JobContext) -> None:
        await asyncio.create_task(asyncio.to_thread(lambda: seen.append(line("in a thread"))))

    jobs = [await add_job() for _ in range(3)]
    stop = asyncio.Event()
    work = {JobKind.execute: Work(handle)}
    task = asyncio.create_task(run_worker(app.state.db, app.state.redis, work, 3, stop, FAST))
    async with asyncio.timeout(10):
        while len(seen) < 3:  # noqa: ASYNC110
            await asyncio.sleep(0.02)
    stop.set()
    await task
    assert {entry["run"] for entry in seen} == {job.run_id for job in jobs}


@pytest.mark.parametrize(
    ("path", "shown"),
    [
        ("/api/auth/callback?code=c0de&state=st4te", "/api/auth/callback?***"),
        ("/api/runs/7/report/s3cret-key/data/a.zip", "/api/runs/7/report/***/data/a.zip"),
        ("/api/runs?limit=5", "/api/runs?limit=5"),
    ],
)
def test_addresses_with_secrets(app: Any, path: str, shown: str) -> None:
    """With them, somebody who reads the log could act as another user."""
    args = ("127.0.0.1:5", "GET", path, "1.1", 200)
    record = logging.LogRecord("uvicorn.access", logging.INFO, "x", 1, '%s - "%s %s HTTP/%s" %d', args, None)
    assert logging.getLogger("uvicorn.access").filter(record)
    assert record.getMessage() == f'127.0.0.1:5 - "GET {shown} HTTP/1.1" 200'
