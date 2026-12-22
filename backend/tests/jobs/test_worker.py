import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import pytest
from sqlalchemy import text

from app.errors import AppError
from app.jobs import JobCancelled, JobContext, Work
from app.models import Job, JobKind, JobStatus, Run, RunStatus, RunStep, StepStatus
from app.runs import lock_run, request_cancel
from app.worker import Timings, run_worker
from tests.jobs.conftest import AddJob

FAST = Timings(poll_s=0.05, beat_s=0.1, lost_after_s=1, cancel_grace_s=0.5, shutdown_grace_s=0.5)


async def wait_for(check: Callable[[], Any], what: str) -> Any:
    for _ in range(200):
        if result := await check():
            return result
        await asyncio.sleep(0.05)
    raise AssertionError(f"timed out waiting for: {what}")


class Harness:
    def __init__(self, app: Any) -> None:
        self.db, self.redis = app.state.db, app.state.redis

    @asynccontextmanager
    async def worker(self, handler: Any, concurrency: int = 2) -> AsyncIterator[asyncio.Event]:
        stop = asyncio.Event()
        work = {JobKind.execute: Work(handler)}
        task = asyncio.create_task(run_worker(self.db, self.redis, work, concurrency, stop, FAST))
        try:
            yield stop
        finally:
            stop.set()
            await asyncio.wait_for(task, 10)

    async def job(self, job: Job) -> Job:
        async with self.db.session() as session:
            return await session.get(Job, job.id)  # type: ignore[no-any-return]

    async def run(self, job: Job) -> Run:
        async with self.db.session() as session:
            return await session.get(Run, job.run_id)  # type: ignore[no-any-return]

    async def finished(self, job: Job) -> Job:
        async def check() -> Job | None:
            row = await self.job(job)
            return row if row.status not in (JobStatus.queued, JobStatus.running) else None

        return await wait_for(check, "the job to finish")  # type: ignore[no-any-return]


@pytest.fixture
def harness(app: Any) -> Harness:
    return Harness(app)


async def until_cancelled(ctx: JobContext) -> None:
    await ctx.cancel.wait()
    raise JobCancelled


async def test_runs_jobs_up_to_the_limit(harness: Harness, add_job: AddJob) -> None:
    active = most = 0

    async def handler(ctx: JobContext) -> None:
        nonlocal active, most
        active += 1
        most = max(most, active)
        await asyncio.sleep(0.15)
        active -= 1

    jobs = [await add_job() for _ in range(6)]
    async with harness.worker(handler, concurrency=3):
        assert {(await harness.finished(job)).status for job in jobs} == {JobStatus.done}
    assert most == 3


async def test_cancel_reaches_a_running_job(harness: Harness, add_job: AddJob) -> None:
    job = await add_job()
    async with harness.worker(until_cancelled):
        await wait_for(lambda: status_is(harness, job, JobStatus.running), "start")
        async with harness.db.begin() as session:
            await request_cancel(session, job.run_id)
        assert (await harness.finished(job)).status == JobStatus.cancelled
    assert (await harness.run(job)).status == RunStatus.cancelled


async def test_a_job_that_ignores_cancel_is_stopped(harness: Harness, add_job: AddJob) -> None:
    async def stubborn(ctx: JobContext) -> None:
        await asyncio.sleep(60)

    job = await add_job()
    async with harness.worker(stubborn):
        await wait_for(lambda: status_is(harness, job, JobStatus.running), "start")
        async with harness.db.begin() as session:
            await request_cancel(session, job.run_id)
        assert (await harness.finished(job)).status == JobStatus.cancelled


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (AppError(422, "x", "The suite has no tests"), "The suite has no tests"),
        (RuntimeError("password=hunter2"), "Something went wrong. The details are in the worker log."),
    ],
)
async def test_an_error_fails_the_run_and_the_worker_goes_on(
    harness: Harness, add_job: AddJob, error: Exception, message: str
) -> None:
    bad, good = await add_job(step=True), await add_job()

    async def handler(ctx: JobContext) -> None:
        if ctx.job.id == bad.id:
            raise error

    async with harness.worker(handler):
        failed = await harness.finished(bad)
        assert (failed.status, failed.error) == (JobStatus.failed, message)
        assert (await harness.finished(good)).status == JobStatus.done
    run = await harness.run(bad)
    assert (run.status, run.error) == (RunStatus.error, message)
    async with harness.db.session() as session:
        step = await session.get(RunStep, bad.step_id)
        assert (step.status, step.error) == (StepStatus.failed, message)


async def test_a_dead_workers_job_is_lost_and_not_repeated(harness: Harness, add_job: AddJob) -> None:
    calls = 0

    async def handler(ctx: JobContext) -> None:
        nonlocal calls
        calls += 1

    job = await add_job()
    async with harness.db.begin() as session:
        await session.execute(
            text("UPDATE jobs SET status='running', claimed_by='dead', heartbeat_at=now() - interval '2 s'")
        )
    async with harness.worker(handler):
        lost = await harness.finished(job)
    assert (lost.status, calls) == (JobStatus.lost, 0)
    run = await harness.run(job)
    assert (run.status, run.error) == (RunStatus.error, "The worker stopped unexpectedly")


async def test_a_long_job_is_not_mistaken_for_a_dead_one(harness: Harness, add_job: AddJob) -> None:
    async def slow(ctx: JobContext) -> None:
        await asyncio.sleep(2)  # twice the time after which a silent job is lost

    job = await add_job()
    async with harness.worker(slow), harness.worker(slow):
        assert (await harness.finished(job)).status == JobStatus.done


async def test_a_worker_that_was_given_up_stops_its_job(harness: Harness, add_job: AddJob) -> None:
    """E.g. after the computer slept: another worker has already reported the job as lost."""
    stopped = asyncio.Event()

    async def handler(ctx: JobContext) -> None:
        await ctx.cancel.wait()
        stopped.set()

    job = await add_job()
    async with harness.worker(handler):
        await wait_for(lambda: status_is(harness, job, JobStatus.running), "start")
        async with harness.db.begin() as session:
            await session.execute(text("UPDATE jobs SET status = 'lost'"))
        await asyncio.wait_for(stopped.wait(), 5)
    assert (await harness.job(job)).status == JobStatus.lost


async def test_shutdown_stops_jobs_and_says_so(harness: Harness, add_job: AddJob) -> None:
    job = await add_job()
    async with harness.worker(until_cancelled) as stop:
        await wait_for(lambda: status_is(harness, job, JobStatus.running), "start")
        waiting = await add_job()
        stop.set()
    assert (await harness.job(job)).status == JobStatus.failed
    assert (await harness.run(job)).error == "The worker was restarted while this was running"
    assert (await harness.job(waiting)).status in (JobStatus.queued, JobStatus.failed)


async def test_the_worker_survives_a_database_outage(
    harness: Harness, add_job: AddJob, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def handler(ctx: JobContext) -> None: ...

    real, failures = harness.db.begin, 0

    def flaky() -> Any:
        nonlocal failures
        failures += 1
        if failures <= 5:
            raise ConnectionError("database is restarting")
        return real()

    job = await add_job()
    monkeypatch.setattr(harness.db, "begin", flaky)
    async with harness.worker(handler):
        assert (await harness.finished(job)).status == JobStatus.done
    assert failures > 5


@pytest.mark.parametrize("dead", [False, True])
async def test_cancel_and_end_at_the_same_moment(harness: Harness, add_job: AddJob, dead: bool) -> None:
    go = asyncio.Event()

    async def handler(ctx: JobContext) -> None:
        await go.wait()
        raise AppError(422, "x", "broken")

    job = await add_job()
    if dead:
        async with harness.db.begin() as session:
            await session.execute(text("UPDATE jobs SET status='running', heartbeat_at=now()"))
    async with harness.worker(handler):
        await wait_for(lambda: status_is(harness, job, JobStatus.running), "start")
        async with harness.db.begin() as session:
            await lock_run(session, job.run_id)
            go.set()
            await asyncio.sleep(1.5 if dead else 0.4)  # now the worker wants to save the end of the job
            await asyncio.wait_for(request_cancel(session, job.run_id), 3)
        ended = await harness.finished(job)
    assert ended.status == (JobStatus.lost if dead else JobStatus.failed)
    assert (await harness.run(job)).status == RunStatus.error


async def status_is(harness: Harness, job: Job, status: JobStatus) -> bool:
    return (await harness.job(job)).status == status
