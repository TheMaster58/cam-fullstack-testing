"""What people decide about generate runs, where both GitLab and our own state have to change."""

from __future__ import annotations

import logging
from uuid import UUID

from app import orchestrator
from app.db import Database
from app.errors import AppError
from app.git_host.base import GitHost, GitHostError, MRState
from app.models import JobKind, Run, RunStep, StepStatus, User
from app.runs import lock_run, request_cancel

logger = logging.getLogger(__name__)


async def request_rerun(
    db: Database, host: GitHost, step_id: UUID, user: User, *, feedback: str | None, fresh: bool = False
) -> None:
    """Until the agent has pushed again, the merge request is a draft, which nobody can merge."""
    async with db.begin() as session:
        step = await session.get(RunStep, step_id)
        if step is None:
            raise AppError(404, "not_found", "Step not found")
        await lock_run(session, step.run_id)
        await session.refresh(step)
        in_review = step.status == StepStatus.in_review
        await orchestrator.rerun(session, step_id, user, feedback=feedback, fresh=fresh)
        if step.mr_iid:
            mr = await host.get_mr(step.mr_iid)
            if mr.state == MRState.opened:
                await host.set_draft(mr.iid, True)
            elif in_review:  # we have not heard about it yet
                raise AppError(409, "already_decided", f"The merge request is already {mr.state}")


async def cancel(db: Database, host: GitHost | None, run_id: int, user: User) -> Run:
    async with db.begin() as session:
        run = await lock_run(session, run_id)
        if run.kind == JobKind.execute:
            return await request_cancel(session, run_id)
        await orchestrator.cancel(session, run_id, user)
        iids = [s.mr_iid for s in await orchestrator.current_steps(session, run) if s.mr_iid]
    if host and iids:
        await close_mr(host, iids[0])
    return run


async def close_mr(host: GitHost, iid: int) -> None:
    """The run has already ended, so a problem with GitLab is only logged."""
    try:
        await host.close(iid)
    except GitHostError as exc:
        logger.warning("The merge request !%s of a cancelled run stays open: %s", iid, exc)
