"""The states of generate runs. No other code changes them.

Every function first locks the run, so what the webhook, the poller, a worker and people report at the same
time is dealt with one after another. The caller commits.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID

import cam
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.environments import resolve_services
from app.errors import AppError
from app.events import append_event
from app.git_host.base import MR, MRState
from app.jobs import enqueue
from app.models import (
    Environment,
    Job,
    JobKind,
    JobStatus,
    Product,
    ReviewedVia,
    Run,
    RunStatus,
    RunStep,
    StepStatus,
    TestSuite,
    User,
)
from app.runs import lock_run

S = StepStatus
# The diagram in PLAN.md, section 7
_NEXT: dict[StepStatus, set[StepStatus]] = {
    S.waiting: {S.queued, S.cancelled},
    S.queued: {S.running, S.failed, S.cancelled},
    S.running: {S.in_review, S.failed, S.cancelled},
    S.in_review: {S.queued, S.merged, S.rejected, S.cancelled},
    S.failed: {S.queued},
    S.merged: set(),
    S.rejected: set(),
    S.cancelled: set(),
}
# `merged` is missing: what the run does then depends on whether there is another step.
_RUN_STATUS = {
    S.queued: RunStatus.queued,
    S.running: RunStatus.running,
    S.in_review: RunStatus.awaiting_review,
    S.failed: RunStatus.error,
    S.rejected: RunStatus.rejected,
    S.cancelled: RunStatus.cancelled,
}


async def start_generate(
    session: AsyncSession, suite: TestSuite, environment: Environment, user: User, instructions: str
) -> Run:
    if suite.pipeline_id is None:
        raise AppError(422, "no_pipeline", f"Choose a pipeline for the suite {suite.name} first")
    if environment.is_production:
        message = f"Agents do not work in {environment.name}, a production environment"
        raise AppError(403, "production", message)
    text = "\n\n".join(part.strip() for part in (suite.spec, instructions) if part.strip())
    if not text:
        raise AppError(422, "no_input", "Say what to test, in the suite or in the instructions")
    await _check_no_other(session, suite.id)
    await resolve_services(session, suite.product_id, environment.id)
    product = await session.get_one(Product, suite.product_id)
    run = Run(
        kind=JobKind.generate,
        suite_id=suite.id,
        environment_id=environment.id,
        pipeline_id=suite.pipeline_id,
        input=text,
        current_position=1,
        triggered_by=user.id,
    )
    session.add(run)
    await session.flush()  # from now on nobody can change the pipeline
    run.runs_path = f"products/{product.slug}/runs/{datetime.now(UTC):%Y-%m-%d}_r{run.id}_{_slug(suite.name)}"
    steps = [
        RunStep(
            run_id=run.id,
            position=position,
            step_name=name,
            agent_name=agent,
            requires_approval=approval,
            status=S.waiting,
        )
        for position, name, agent, approval in await _pipeline(session, suite.pipeline_id)
    ]
    for group in _groups(steps):
        last = group[-1]
        branch = f"cam-fullstack-testing/r{run.id}/{last.position:02}-{_slug(last.agent_name)}"
        for step in group:
            step.branch = branch
    session.add_all(steps)
    await session.flush()
    await _queue(session, run, _groups(steps)[0], user.id)
    return run


async def _check_no_other(session: AsyncSession, suite_id: UUID) -> None:
    """Two runs would write the same tests. The lock lasts until the caller commits."""
    suite = await session.get_one(TestSuite, suite_id, with_for_update={"key_share": True})
    active = [status for status in RunStatus if status.active]
    other = await session.scalar(
        select(Run.id)
        .where(Run.suite_id == suite_id, Run.kind == JobKind.generate, Run.status.in_(active))
        .limit(1)
    )
    if other:
        message = f"Agents already work on {suite.name} in run #{other}. Finish or stop that run first."
        raise AppError(409, "already_running", message)


async def step_started(session: AsyncSession, step_id: UUID) -> None:
    run, group, _ = await _load(session, step_id)
    now = datetime.now(UTC)
    await _move(session, run, group, S.running)
    run.started_at = run.started_at or now
    for step in group:
        step.started_at = now


async def step_pushed(
    session: AsyncSession, step_id: UUID, mr: MR, head_sha: str, results: Sequence[cam.StepResult]
) -> bool:
    """False: the run was cancelled in the meantime, so the merge request has to be closed."""
    run, group, steps = await _load(session, step_id)
    for step in group:
        step.mr_iid, step.mr_url, step.head_sha = mr.iid, mr.web_url, head_sha
        for result in results:
            if result.position == step.position:
                step.output_md = result.output
                step.prompt_version_ids = result.prompt_version_ids
                step.changed_files = dict(result.changed_files)
    if run.cancel_requested_at:
        await _move(session, run, group, S.cancelled)
        _drop_waiting(steps)
        return False
    await _move(session, run, group, S.in_review)
    return True


async def step_failed(session: AsyncSession, step_id: UUID, error: str) -> None:
    run, group, _ = await _load(session, step_id)
    await _move(session, run, group, S.failed, error)


async def rerun(
    session: AsyncSession, step_id: UUID, user: User, *, feedback: str | None, fresh: bool = False
) -> None:
    """`feedback` is what the agent should do better. `fresh`: without its earlier work.

    An attempt that failed has not used its feedback, so without a new one it is kept.
    """
    run, group, steps = await _load(session, step_id)
    _check(group, S.queued)
    planned = [(s.position, s.step_name, s.agent_name, s.requires_approval) for s in steps]
    if run.pipeline_id is None or planned != await _pipeline(session, run.pipeline_id):
        message = "The pipeline was changed after this run had started. Start a new run."
        raise AppError(409, "pipeline_changed", message)
    if not run.status.active and run.suite_id:
        await _check_no_other(session, run.suite_id)
    if group[-1].status == S.failed:
        feedback, fresh = feedback or group[-1].feedback, fresh or group[-1].fresh
    for step in group:
        step.attempt += 1
        step.feedback, step.fresh = feedback, fresh
    await _queue(session, run, group, user.id)


async def on_mr_state(session: AsyncSession, mr: MR, *, via: ReviewedVia | str, reviewer: str | None) -> bool:
    """Call it as often as you like with what GitLab says. True: it was news, and the run went on."""
    if mr.state == MRState.opened:
        return False
    found = await session.scalar(
        select(RunStep.id).where(RunStep.branch == mr.source_branch, RunStep.mr_iid == mr.iid).limit(1)
    )
    if found is None:
        return False
    run, group, steps = await _load(session, found)
    if group[-1].status != S.in_review:
        return False
    for step in group:
        step.reviewed_by, step.reviewed_via = reviewer, ReviewedVia(via)
        step.merge_sha = mr.merge_sha
    if mr.state == MRState.closed:
        await _move(session, run, group, S.rejected)
        _drop_waiting(steps)
        return True
    _check(group, S.merged)
    for step in group:
        step.status, step.finished_at = S.merged, datetime.now(UTC)
    rest = [step for step in steps if step.position > group[-1].position]
    if rest:
        assert run.triggered_by
        await _queue(session, run, _groups(rest)[0], run.triggered_by)
    else:
        await _set_run(session, run, RunStatus.completed, group[-1], None)
    return True


async def cancel(session: AsyncSession, run_id: int, user: User) -> None:
    """At once, unless an agent is working: then its worker stops it within seconds."""
    run = await lock_run(session, run_id)
    steps, group = await _steps(session, run_id), await current_steps(session, run)
    if not run.status.active or not group:
        raise AppError(409, "invalid_state", f"Run #{run_id} has already finished")
    jobs = await session.scalars(
        select(Job)
        .where(Job.run_id == run_id, Job.status.in_([JobStatus.queued, JobStatus.running]))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    for job in jobs:
        if job.status == JobStatus.running:
            run.cancel_requested_at = run.cancel_requested_at or datetime.now(UTC)
            return
        job.status = JobStatus.cancelled
    await _move(session, run, group, S.cancelled)
    _drop_waiting(steps)


async def current_steps(session: AsyncSession, run: Run) -> list[RunStep]:
    """Those that are being worked on or reviewed together."""
    groups = _groups(await _steps(session, run.id))
    return next((g for g in groups if g[0].position == run.current_position), [])


async def job_failed(session: AsyncSession, job: Job, error: str) -> None:
    """For the worker. Does nothing if the job had already saved its result."""
    assert job.step_id
    run, group, _ = await _load(session, job.step_id)
    if run.cancel_requested_at:
        await job_cancelled(session, job)
    elif group[0].status in (S.queued, S.running):
        await step_failed(session, job.step_id, error)


async def job_cancelled(session: AsyncSession, job: Job) -> None:
    assert job.step_id
    run, group, steps = await _load(session, job.step_id)
    if group[0].status in (S.queued, S.running):
        await _move(session, run, group, S.cancelled)
        _drop_waiting(steps)


async def _pipeline(session: AsyncSession, pipeline_id: UUID) -> list[tuple[int, str, str, bool]]:
    step, agent = cam.models.PipelineStep, cam.models.Agent
    rows = await session.execute(
        select(step.position, step.name, agent.name, step.requires_approval)
        .join(agent, agent.id == step.agent_id)
        .where(step.pipeline_id == pipeline_id)
        .order_by(step.position)
    )
    return [(position, name, agent_name, approval) for position, name, agent_name, approval in rows]


def _groups(steps: Sequence[RunStep]) -> list[list[RunStep]]:
    """Steps that share a merge request: up to and including one that needs an approval, or the last one."""
    if not steps:
        return []
    groups: list[list[RunStep]] = [[]]
    for step in steps:
        if groups[-1] and groups[-1][-1].requires_approval:
            groups.append([])
        groups[-1].append(step)
    return groups


async def _steps(session: AsyncSession, run_id: int) -> list[RunStep]:
    query = select(RunStep).where(RunStep.run_id == run_id).order_by(RunStep.position)
    return list(await session.scalars(query, execution_options={"populate_existing": True}))


async def _load(session: AsyncSession, step_id: UUID) -> tuple[Run, list[RunStep], list[RunStep]]:
    """The locked run, the steps that share a merge request with this one, and all steps."""
    run_id = await session.scalar(select(RunStep.run_id).where(RunStep.id == step_id))
    if run_id is None:
        raise AppError(404, "not_found", "Step not found")
    run = await lock_run(session, run_id)
    steps = await _steps(session, run_id)
    group = next(g for g in _groups(steps) if any(s.id == step_id for s in g))
    return run, group, steps


def _check(group: Sequence[RunStep], to: StepStatus) -> None:
    for step in group:
        if to not in _NEXT[step.status]:
            was, wanted = step.status.replace("_", " "), to.replace("_", " ")
            message = f"This is not possible now: the step {step.agent_name} is {was}, not {wanted}"
            raise AppError(409, "invalid_state", message)


async def _move(
    session: AsyncSession, run: Run, group: Sequence[RunStep], to: StepStatus, error: str | None = None
) -> None:
    _check(group, to)
    finished = to not in (S.queued, S.running, S.in_review)
    for step in group:
        step.status, step.error = to, error
        step.finished_at = datetime.now(UTC) if finished else None
    await _set_run(session, run, _RUN_STATUS[to], group[-1], error)


async def _queue(session: AsyncSession, run: Run, group: Sequence[RunStep], user_id: UUID) -> None:
    new = run.started_at is None
    for step in group:
        step.triggered_by = user_id
    run.current_position, run.cancel_requested_at = group[0].position, None
    if new and group[0].status == S.waiting:
        for step in group:
            step.status = S.queued
    else:
        await _move(session, run, group, S.queued)
    await enqueue(session, JobKind.generate, run.id, group[0].id)


def _drop_waiting(steps: Sequence[RunStep]) -> None:
    for step in steps:
        if step.status == S.waiting:
            step.status = S.cancelled


async def _set_run(
    session: AsyncSession, run: Run, status: RunStatus, step: RunStep, error: str | None
) -> None:
    run.status, run.error = status, error
    run.finished_at = None if status.active else datetime.now(UTC)
    payload = {"position": step.position, "agent": step.agent_name} | ({"error": error} if error else {})
    await append_event(session, run.id, f"run.{status}", payload, step_id=step.id)


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-") or "suite"
