"""The job queue: a table in Postgres, so that a job and the state it belongs to change together."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass, field
from uuid import UUID

from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Database
from app.models import Job, JobKind, JobStatus
from app.runs import cancel_run, fail_run


class JobCancelled(Exception):
    """A handler raises this when it stopped because of `ctx.cancel`."""


@dataclass
class JobContext:
    job: Job
    db: Database
    redis: Redis
    cancel: asyncio.Event = field(default_factory=asyncio.Event)  # set: stop soon, raise JobCancelled


@dataclass(frozen=True)
class Work:
    """What a worker does for one kind of job.

    `handle` saves the result itself. The other two are called when it could not finish.
    """

    handle: Callable[[JobContext], Awaitable[None]]
    on_failure: Callable[[AsyncSession, Job, str], Awaitable[None]] = fail_run
    on_cancel: Callable[[AsyncSession, Job], Awaitable[None]] = cancel_run


async def enqueue(session: AsyncSession, kind: JobKind, run_id: int, step_id: UUID | None = None) -> Job:
    """Workers see the job once the caller commits."""
    job = Job(kind=kind, run_id=run_id, step_id=step_id)
    session.add(job)
    await session.flush()
    return job


async def claim(session: AsyncSession, kinds: Collection[JobKind], worker_id: str) -> Job | None:
    """The oldest waiting job. Jobs that another worker is taking right now are skipped."""
    job = await session.scalar(
        select(Job)
        .where(Job.status == JobStatus.queued, Job.kind.in_(kinds))
        .order_by(Job.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job is not None:
        job.status, job.claimed_by, job.heartbeat_at = JobStatus.running, worker_id, func.now()
        await session.flush()
    return job
