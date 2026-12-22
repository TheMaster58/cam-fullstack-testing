"""How many runs may be active at the same time."""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID

import pytest

from app.limits import check_limits
from app.models import JobKind, Role, Run, RunStatus, User
from tests.conftest import AddUser
from tests.execute.conftest import World
from tests.generate.conftest import Studio, studio

__all__ = ["studio"]


@pytest.fixture
def limit(app: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    def set_limits(per_user: int, total: int) -> None:
        monkeypatch.setattr(app.state.settings, "max_active_runs_per_user", per_user)
        monkeypatch.setattr(app.state.settings, "max_active_runs", total)

    return set_limits


async def test_runs_per_user(world: World, limit: Any, user: AddUser) -> None:
    limit(2, 10)
    suite = await world.suite()
    url, body = f"/suites/{suite['id']}/runs", {"environment_id": world.qa["id"]}
    first = await world.start(suite)
    await world.start(suite)
    message = await world.refused("POST", url, body, 429)
    assert message == "You have reached the limit of active runs (2). Wait until one of them has finished."

    other = await user(Role.qa, login="bob")
    assert (await other.post(f"/api{url}", json=body)).status_code == 201
    await world.ok("POST", f"/runs/{first['id']}/cancel")
    await world.start(suite)


async def test_runs_in_total(world: World, limit: Any, user: AddUser) -> None:
    limit(5, 1)
    suite = await world.suite()
    await world.start(suite)
    other = await user(Role.qa, login="bob")
    response = await other.post(f"/api/suites/{suite['id']}/runs", json={"environment_id": world.qa["id"]})
    assert (response.status_code, response.json()["error"]) == (
        429,
        {
            "code": "too_many_runs",
            "message": "The app has reached its limit of active runs (1). Try again in a few minutes.",
        },
    )


async def test_starts_at_once_stay_below_the_limit(world: World, limit: Any) -> None:
    """The second one waits until the first one can be seen, and counted."""
    limit(1, 10)
    suite = await world.suite()
    url, body = f"/api/suites/{suite['id']}/runs", {"environment_id": world.qa["id"]}
    me = await world.ok("GET", "/me")
    async with world.app.state.db.begin() as session:
        user = await session.get_one(User, UUID(me["id"]))
        await check_limits(session, user, world.app.state.settings)
        second = asyncio.create_task(world.client.post(url, json=body))
        done, _ = await asyncio.wait({second}, timeout=1)
        assert not done
        session.add(Run(kind=JobKind.execute, status=RunStatus.queued, triggered_by=user.id))
    assert (await second).status_code == 429


async def test_runs_in_review_do_not_count(studio: Studio, limit: Any) -> None:
    """They wait for people, not for workers."""
    limit(1, 1)
    await studio.begin(True)
    await studio.review()
    await studio.start(studio.suite_row)


async def test_generate_runs_count_too(studio: Studio, limit: Any) -> None:
    limit(1, 5)
    await studio.begin(True)
    await studio.start(studio.suite_row)
    body = {"environment_id": studio.qa["id"]}
    await studio.refused("POST", f"/suites/{studio.suite_row['id']}/generate", body, 429)


async def test_one_generate_run_per_suite(studio: Studio) -> None:
    await studio.begin(True)
    url, body = f"/suites/{studio.suite_row['id']}/generate", {"environment_id": studio.qa["id"]}
    answers = await asyncio.gather(*(studio.client.post(f"/api{url}", json=body) for _ in range(4)))
    assert sorted(a.status_code for a in answers) == [201, 409, 409, 409]
    run_id = next(a.json()["id"] for a in answers if a.status_code == 201)
    message = f"Agents already work on Orders: Smoke! in run #{run_id}. Finish or stop that run first."
    assert await studio.refused("POST", url, body, 409) == message

    await studio.review(run_id=run_id)
    assert await studio.refused("POST", url, body, 409) == message  # a review can take days
    await studio.ok("POST", f"/runs/{run_id}/cancel")
    await studio.generate()


async def test_a_failed_run_cannot_go_on_beside_another_one(studio: Studio) -> None:
    from app import orchestrator

    await studio.begin(True)
    old = await studio.generate()
    [step] = await studio.steps(old)
    async with studio.db.begin() as session:
        await orchestrator.step_failed(session, step.id, "Oh no")
    new = await studio.generate()
    body = {"feedback": None, "fresh": False}
    message = await studio.refused("POST", f"/steps/{step.id}/rerun", body, 409)
    assert f"in run #{new}" in message
    await studio.ok("POST", f"/runs/{new}/cancel")
    await studio.ok("POST", f"/steps/{step.id}/rerun", body)
