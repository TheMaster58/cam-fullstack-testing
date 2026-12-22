"""Changes to a run that are the same for both kinds. All of them leave a finished run alone."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import AppError
from app.events import append_event
from app.models import Job, JobStatus, Run, RunStatus, RunStep, StepStatus


async def lock_run(session: AsyncSession, run_id: int) -> Run:
    """Everything that changes a run's status starts with this, so changes happen one after another.

    To avoid deadlocks, always lock the run before its jobs. `key_share` lets others go on adding events.
    """
    run = await session.get(Run, run_id, with_for_update={"key_share": True}, populate_existing=True)
    if run is None:
        raise AppError(404, "not_found", f"Run #{run_id} not found")
    return run


async def request_cancel(session: AsyncSession, run_id: int) -> Run:
    """Cancels a waiting run at once. A running one is stopped by its worker within seconds."""
    run = await lock_run(session, run_id)
    if not run.status.active:
        raise AppError(409, "already_finished", f"Run #{run_id} has already finished")
    jobs = await session.scalars(
        select(Job)
        .where(Job.run_id == run_id, Job.status.in_([JobStatus.queued, JobStatus.running]))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    running = False
    for job in jobs:
        if job.status == JobStatus.running:
            running = True
        else:
            job.status = JobStatus.cancelled
            await cancel_run(session, job)
    if running:
        run.cancel_requested_at = run.cancel_requested_at or datetime.now(UTC)
    await session.flush()
    return run


async def fail_run(session: AsyncSession, job: Job, message: str) -> None:
    await _end(session, job, RunStatus.error, StepStatus.failed, message)


async def cancel_run(session: AsyncSession, job: Job) -> None:
    await _end(session, job, RunStatus.cancelled, StepStatus.cancelled, None)


async def _end(
    session: AsyncSession, job: Job, status: RunStatus, step_status: StepStatus, error: str | None
) -> None:
    run = await lock_run(session, job.run_id)
    if not run.status.active:
        return
    now = datetime.now(UTC)
    run.status, run.error, run.finished_at = status, error, now
    if job.step_id and (step := await session.get(RunStep, job.step_id)):
        step.status, step.error, step.finished_at = step_status, error, now
    await append_event(
        session, run.id, f"run.{status}", {"error": error} if error else {}, step_id=job.step_id
    )
