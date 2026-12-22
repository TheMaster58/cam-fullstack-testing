"""The states of a generate run, without agents: each test plays the worker and the reviewer."""

from __future__ import annotations

import asyncio
import re
from typing import Any
from uuid import UUID

import cam
import pytest
from sqlalchemy import select

from app import orchestrator
from app.errors import AppError
from app.git_host.base import MR, MRState
from app.models import Job, JobStatus, Run, RunStep, StepStatus, TestSuite, User
from tests.generate.conftest import Studio

SHA, MERGED = "a" * 40, "b" * 40


def result(position: int = 1, output: str = "Done") -> cam.StepResult:
    versions = {"planner": "0b0f2ed0-0000-0000-0000-000000000001"}
    return cam.StepResult(position, "x", "planner", output, versions, {}, True, None, 5)


def mr(run_id: int, state: MRState = MRState.opened, *, iid: int = 1, number: str = "01-planner") -> MR:
    branch = f"cam-fullstack-testing/r{run_id}/{number}"
    merged = MERGED if state == MRState.merged else None
    return MR(iid, state, "T", f"https://git/{iid}", branch, "main", SHA, False, False, None, merged)


class Play:
    def __init__(self, studio: Studio, run_id: int) -> None:
        self.studio, self.id = studio, run_id

    async def do(self, function: Any, *args: Any, **values: Any) -> Any:
        async with self.studio.db.begin() as session:
            return await function(session, *args, **values)

    async def step(self, position: int = 1) -> RunStep:
        return (await self.studio.steps(self.id))[position - 1]

    async def start(self, position: int = 1) -> None:
        await self.do(orchestrator.step_started, (await self.step(position)).id)

    async def push(self, position: int = 1, **values: Any) -> bool:
        step = await self.step(position)
        number = f"{position:02}-{step.agent_name}"
        request = mr(self.id, iid=position, number=number)
        return await self.do(orchestrator.step_pushed, step.id, request, SHA, [result(position)])  # type: ignore[no-any-return]

    async def decide(self, state: MRState, position: int = 1, reviewer: str | None = None) -> bool:
        number = f"{position:02}-{(await self.step(position)).agent_name}"
        request = mr(self.id, state, iid=position, number=number)
        return await self.do(orchestrator.on_mr_state, request, via="app", reviewer=reviewer)  # type: ignore[no-any-return]

    async def user(self) -> User:
        async with self.studio.db.session() as session:
            return await session.scalar(select(User).limit(1))  # type: ignore[no-any-return]

    async def rerun(self, position: int = 1, feedback: str | None = "Better!", fresh: bool = False) -> None:
        step = await self.step(position)
        await self.do(orchestrator.rerun, step.id, await self.user(), feedback=feedback, fresh=fresh)

    async def reach(self, status: StepStatus) -> None:
        if status == StepStatus.queued:
            return
        if status == StepStatus.cancelled:
            await self.do(orchestrator.cancel, self.id, await self.user())
            return
        await self.start()
        if status == StepStatus.running:
            return
        if status == StepStatus.failed:
            await self.do(orchestrator.step_failed, (await self.step()).id, "Broken")
            return
        await self.push()
        if status in (StepStatus.merged, StepStatus.rejected):
            await self.decide(MRState.merged if status == StepStatus.merged else MRState.closed)

    async def jobs(self) -> list[Job]:
        async with self.studio.db.session() as session:
            return list(
                await session.scalars(select(Job).where(Job.run_id == self.id).order_by(Job.created_at))
            )


@pytest.fixture
async def play(studio: Studio) -> Play:
    await studio.begin(True, True)
    return Play(studio, await studio.generate())


async def test_start(play: Play) -> None:
    run = await play.studio.run(play.id)
    assert await play.studio.statuses(play.id) == ("queued", ["queued", "waiting"])
    assert run.kind == "generate" and run.current_position == 1
    assert run.input == "Test the orders.\n\nOnly GET."
    assert re.fullmatch(rf"products/orders/runs/\d{{4}}-\d\d-\d\d_r{play.id}_orders-smoke", run.runs_path)
    [job] = await play.jobs()
    assert job.step_id == (await play.step()).id
    first = await play.step()
    assert (first.agent_name, first.step_name, first.attempt, first.requires_approval) == (
        "planner",
        "Planner",
        1,
        True,
    )
    assert first.branch == f"cam-fullstack-testing/r{play.id}/01-planner"


async def test_the_whole_way(play: Play) -> None:
    await play.reach(StepStatus.in_review)
    assert await play.studio.statuses(play.id) == ("awaiting_review", ["in_review", "waiting"])
    step = await play.step()
    assert (step.mr_iid, step.mr_url, step.head_sha, step.output_md) == (1, "https://git/1", SHA, "Done")
    assert step.prompt_version_ids == result().prompt_version_ids

    assert await play.decide(MRState.merged, reviewer="rita")
    assert await play.studio.statuses(play.id) == ("queued", ["merged", "queued"])
    step = await play.step()
    assert (step.merge_sha, step.reviewed_by, step.reviewed_via) == (MERGED, "rita", "app")
    assert (await play.studio.run(play.id)).current_position == 2
    assert [j.step_id for j in await play.jobs()] == [s.id for s in await play.studio.steps(play.id)]

    await play.start(2)
    await play.push(2)
    assert await play.decide(MRState.merged, 2)
    assert await play.studio.statuses(play.id) == ("completed", ["merged", "merged"])
    assert (await play.studio.run(play.id)).finished_at
    types = [e.type for e in await play.studio.stored(play.id)]
    once = ["run.running", "run.awaiting_review"]
    assert types == [*once, "run.queued", *once, "run.completed"]


async def test_reported_twice_at_once(play: Play) -> None:
    """The webhook, the poller and the app all see the same merge."""
    await play.reach(StepStatus.in_review)
    assert sorted(await asyncio.gather(*(play.decide(MRState.merged) for _ in range(4)))) == [False] * 3 + [
        True
    ]
    assert len(await play.jobs()) == 2


async def test_other_merge_requests_change_nothing(play: Play) -> None:
    await play.reach(StepStatus.in_review)
    assert not await play.decide(MRState.opened)
    foreign = mr(play.id, MRState.merged, number="99-other")
    assert not await play.do(orchestrator.on_mr_state, foreign, via="gitlab", reviewer=None)
    assert (await play.studio.run(play.id)).status == "awaiting_review"


async def test_rejected(play: Play) -> None:
    await play.reach(StepStatus.rejected)
    assert await play.studio.statuses(play.id) == ("rejected", ["rejected", "cancelled"])
    assert (await play.studio.run(play.id)).finished_at


async def test_request_changes(play: Play) -> None:
    await play.reach(StepStatus.in_review)
    await play.rerun(feedback="Fewer scenarios")
    step = await play.step()
    assert await play.studio.statuses(play.id) == ("queued", ["queued", "waiting"])
    assert (step.attempt, step.feedback, step.fresh, step.mr_iid) == (2, "Fewer scenarios", False, 1)
    assert step.triggered_by == (await play.user()).id
    assert [j.step_id for j in await play.jobs()] == [step.id, step.id]


async def test_again_after_a_failure(play: Play) -> None:
    await play.reach(StepStatus.failed)
    run = await play.studio.run(play.id)
    assert (run.status, run.error, (await play.step()).error) == ("error", "Broken", "Broken")
    assert run.finished_at
    await play.rerun(feedback=None, fresh=True)
    run, step = await play.studio.run(play.id), await play.step()
    assert (run.status, run.error, run.finished_at) == ("queued", None, None)
    assert (step.status, step.error, step.fresh, step.feedback) == ("queued", None, True, None)


ALLOWED = {
    "start": {StepStatus.queued},
    "push": {StepStatus.running},
    "fail": {StepStatus.queued, StepStatus.running},
    "rerun": {StepStatus.in_review, StepStatus.failed},
    "cancel": {StepStatus.queued, StepStatus.running, StepStatus.in_review},
}


@pytest.mark.parametrize("action", ALLOWED)
@pytest.mark.parametrize("status", [s for s in StepStatus if s != StepStatus.waiting])
async def test_only_allowed_transitions(play: Play, status: StepStatus, action: str) -> None:
    await play.reach(status)
    before = await play.studio.statuses(play.id)
    step = await play.step()

    async def act() -> None:
        if action == "start":
            await play.start()
        elif action == "push":
            await play.push()
        elif action == "fail":
            await play.do(orchestrator.step_failed, step.id, "Broken")
        elif action == "rerun":
            await play.rerun()
        else:
            await play.do(orchestrator.cancel, play.id, await play.user())

    # After the first step was merged, the run can still be cancelled: its second step is waiting for a worker
    if status in ALLOWED[action] or (action, status) == ("cancel", StepStatus.merged):
        await act()
        return
    with pytest.raises(AppError) as caught:
        await act()
    assert (caught.value.status, caught.value.code) == (409, "invalid_state")
    assert await play.studio.statuses(play.id) == before


@pytest.mark.parametrize("state", [MRState.merged, MRState.closed])
@pytest.mark.parametrize("status", [s for s in StepStatus if s not in ("waiting", "in_review")])
async def test_reviews_count_only_in_review(play: Play, status: StepStatus, state: MRState) -> None:
    await play.reach(status)
    before = await play.studio.statuses(play.id)
    assert not await play.decide(state)
    assert await play.studio.statuses(play.id) == before


async def test_cancel(play: Play) -> None:
    await play.do(orchestrator.cancel, play.id, await play.user())
    assert await play.studio.statuses(play.id) == ("cancelled", ["cancelled", "cancelled"])
    assert [j.status for j in await play.jobs()] == [JobStatus.cancelled]


async def test_cancelled_while_it_was_being_pushed(play: Play) -> None:
    await play.start()
    async with play.studio.db.begin() as session:
        (await session.get(Job, (await play.jobs())[0].id)).status = JobStatus.running
    await play.do(orchestrator.cancel, play.id, await play.user())
    assert (await play.studio.run(play.id)).status == "running"  # its worker stops it
    assert not await play.push()
    assert await play.studio.statuses(play.id) == ("cancelled", ["cancelled", "cancelled"])


async def test_a_job_that_fails_after_the_cancel(play: Play) -> None:
    await play.start()
    async with play.studio.db.begin() as session:
        (await session.get(Job, (await play.jobs())[0].id)).status = JobStatus.running
    await play.do(orchestrator.cancel, play.id, await play.user())
    await play.do(orchestrator.job_failed, (await play.jobs())[0], "Broken")
    assert await play.studio.statuses(play.id) == ("cancelled", ["cancelled", "cancelled"])


async def test_steps_without_approval_belong_to_the_next_one(studio: Studio) -> None:
    await studio.begin(False, True, False)
    play = Play(studio, await studio.generate())
    await play.start()
    assert await studio.statuses(play.id) == ("running", ["running", "running", "waiting"])
    first, second, third = await studio.steps(play.id)
    assert first.branch == second.branch == f"cam-fullstack-testing/r{play.id}/02-writer"
    assert third.branch.endswith("/03-reviewer")
    request = mr(play.id, number="02-writer")
    results = [result(1, "One"), result(2, "Two")]
    await play.do(orchestrator.step_pushed, first.id, request, SHA, results)
    assert [s.output_md for s in await studio.steps(play.id)] == ["One", "Two", None]
    await play.do(orchestrator.rerun, second.id, await play.user(), feedback="Both!")
    assert await studio.statuses(play.id) == ("queued", ["queued", "queued", "waiting"])
    assert (await play.jobs())[-1].step_id == first.id
    await play.start()
    await play.do(orchestrator.step_pushed, first.id, request, SHA, results)
    merged = mr(play.id, MRState.merged, number="02-writer")
    await play.do(orchestrator.on_mr_state, merged, via="gitlab", reviewer=None)
    assert await studio.statuses(play.id) == ("queued", ["merged", "merged", "queued"])


async def test_what_cannot_start(studio: Studio) -> None:
    await studio.begin(True)
    path = f"/suites/{studio.suite_row['id']}/generate"
    assert "environment" in await studio.refused("POST", path, {}, 422)
    live = await studio.environment("live", is_production=True)
    assert "production" in await studio.refused("POST", path, {"environment_id": live["id"]}, 403)
    empty = await studio.environment("empty")
    assert "not set up" in await studio.refused("POST", path, {"environment_id": empty["id"]}, 422)
    async with studio.db.begin() as session:
        (await session.get(TestSuite, UUID(studio.suite_row["id"]))).spec = " "
    body = {"environment_id": studio.qa["id"]}
    assert "what to test" in await studio.refused("POST", path, body, 422)
    plain = await studio.suite(name="Plain")
    message = await studio.refused("POST", f"/suites/{plain['id']}/generate", body, 422)
    assert "pipeline" in message
    async with studio.db.session() as session:
        assert list(await session.scalars(select(Run))) == []


async def test_a_changed_pipeline_stops_a_rerun(play: Play) -> None:
    await play.reach(StepStatus.failed)
    studio = play.studio
    steps = [{"name": "Only", "agent_id": studio.agents["writer"]["id"]}]
    response = await studio.client.put(
        f"/api/pipelines/{studio.pipeline['id']}",
        json={"name": "bdd", "steps": steps},
        headers={"If-Match": studio.pipeline["updated_at"]},
    )
    assert response.status_code == 200
    with pytest.raises(AppError, match="pipeline"):
        await play.rerun()


async def test_the_pipeline_of_a_suite_is_in_use(studio: Studio) -> None:
    await studio.begin(True)
    message = await studio.refused("DELETE", f"/pipelines/{studio.pipeline['id']}", None, 409)
    assert "Orders: Smoke!" in message


async def test_failed_generate_runs_are_not_on_the_dashboard(play: Play) -> None:
    await play.reach(StepStatus.failed)
    assert await play.studio.ok("GET", "/dashboard") == []


async def test_only_qa_can_generate(studio: Studio, user: Any) -> None:
    await studio.begin(True)
    viewer = await user()
    path = f"/api/suites/{studio.suite_row['id']}/generate"
    assert (await viewer.post(path, json={"environment_id": studio.qa["id"]})).status_code == 403
