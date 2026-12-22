from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from app.jobs import enqueue
from app.models import Job, JobKind, Run, RunStep

AddJob = Callable[..., Awaitable[Job]]


@pytest.fixture
def add_job(app: Any) -> AddJob:
    """A queued run with its job. `step=True` adds a step that the job belongs to."""

    async def add(kind: JobKind = JobKind.execute, *, step: bool = False) -> Job:
        async with app.state.db.begin() as session:
            run = Run(kind=kind)
            session.add(run)
            await session.flush()
            step_id = None
            if step:
                row = RunStep(run_id=run.id, position=1, agent_name="planner")
                session.add(row)
                await session.flush()
                step_id = row.id
            return await enqueue(session, kind, run.id, step_id)

    return add
