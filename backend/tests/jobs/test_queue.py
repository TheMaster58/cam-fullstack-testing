import asyncio
from typing import Any

import pytest

from app.errors import AppError
from app.jobs import claim, enqueue
from app.models import Job, JobKind, JobStatus, Run, RunStatus
from app.runs import cancel_run, fail_run, request_cancel
from tests.jobs.conftest import AddJob

BOTH = [JobKind.execute, JobKind.generate]


async def take(db: Any, kinds: list[JobKind] = BOTH, worker: str = "w") -> Job | None:
    async with db.begin() as session:
        return await claim(session, kinds, worker)


async def test_oldest_job_first_and_only_the_wanted_kinds(app: Any, add_job: AddJob) -> None:
    db = app.state.db
    first, other, second = await add_job(), await add_job(JobKind.generate), await add_job()
    taken = [await take(db, [JobKind.execute]) for _ in range(3)]
    assert [j and j.id for j in taken] == [first.id, second.id, None]
    assert (await take(db)).id == other.id  # type: ignore[union-attr]


async def test_no_job_is_taken_twice(app: Any, add_job: AddJob) -> None:
    jobs = {(await add_job()).id for _ in range(15)}
    taken = await asyncio.gather(*(take(app.state.db, worker=f"w{i}") for i in range(15)))
    assert {j.id for j in taken if j} <= jobs
    assert len({j.id for j in taken if j}) == len([j for j in taken if j])
    rest = [j for _ in range(15) if (j := await take(app.state.db))]
    assert len(rest) + len([j for j in taken if j]) == 15


async def test_a_rolled_back_transaction_leaves_no_job(app: Any) -> None:
    async with app.state.db.session() as session:
        run = Run(kind=JobKind.execute)
        session.add(run)
        await session.flush()
        await enqueue(session, JobKind.execute, run.id)
    assert await take(app.state.db) is None


async def test_cancelling_a_waiting_run_takes_effect_at_once(app: Any, add_job: AddJob) -> None:
    job = await add_job(step=True)
    async with app.state.db.begin() as session:
        run = await request_cancel(session, job.run_id)
    assert (run.status, run.finished_at is not None) == (RunStatus.cancelled, True)
    assert await take(app.state.db) is None


async def test_cancelling_a_running_run_only_asks_for_it(app: Any, add_job: AddJob) -> None:
    job = await add_job()
    await take(app.state.db)
    async with app.state.db.begin() as session:
        run = await request_cancel(session, job.run_id)
    assert run.status != RunStatus.cancelled and run.cancel_requested_at is not None


async def test_cancelling_a_finished_or_unknown_run(app: Any, add_job: AddJob) -> None:
    job = await add_job()
    async with app.state.db.begin() as session:
        await request_cancel(session, job.run_id)
    for run_id, status in ((job.run_id, 409), (987654321, 404)):
        with pytest.raises(AppError) as caught:
            async with app.state.db.begin() as session:
                await request_cancel(session, run_id)
        assert caught.value.status == status


async def test_a_finished_run_keeps_its_result(app: Any, add_job: AddJob) -> None:
    """A worker may die right after saving the result, before it could mark the job as done."""
    job = await add_job()
    async with app.state.db.begin() as session:
        (await session.get(Run, job.run_id)).status = RunStatus.passed
    async with app.state.db.begin() as session:
        await fail_run(session, job, "The worker stopped")
        await cancel_run(session, job)
    async with app.state.db.session() as session:
        run = await session.get(Run, job.run_id)
        assert (run.status, run.error) == (RunStatus.passed, None)
        assert (await session.get(Job, job.id)).status == JobStatus.queued
