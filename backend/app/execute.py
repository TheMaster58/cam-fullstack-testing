"""Execute runs. Phase 9 replaces this placeholder, which only shows that jobs, events and cancel work."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from app.events import append_event
from app.jobs import JobCancelled, JobContext
from app.models import Run, RunStatus

_TICKS = 5


async def handle(ctx: JobContext) -> None:
    run_id = ctx.job.run_id
    async with ctx.db.begin() as session:
        run = await session.get_one(Run, run_id)
        run.status, run.started_at = RunStatus.running, datetime.now(UTC)
    for tick in range(1, _TICKS + 1):
        async with ctx.db.begin() as session:
            await append_event(session, run_id, "log", {"text": f"Placeholder {tick} of {_TICKS}"})
        try:
            await asyncio.wait_for(ctx.cancel.wait(), 1)
            raise JobCancelled
        except TimeoutError:
            pass
    async with ctx.db.begin() as session:
        run = await session.get_one(Run, run_id)
        run.status, run.finished_at = RunStatus.passed, datetime.now(UTC)
