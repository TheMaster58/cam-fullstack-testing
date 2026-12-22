from __future__ import annotations

from app.models import Role, RunStatus
from tests.conftest import AddUser
from tests.execute.conftest import World
from tests.generate.conftest import Studio, studio
from tests.operation.conftest import AddRun

__all__ = ["studio"]


async def test_your_runs_that_have_finished(world: World, add_run: AddRun, user: AddUser) -> None:
    suite = await world.suite()
    first = await add_run(suite, events=("test.end", "run.passed"))
    second = await add_run(suite, status=RunStatus.failed, events=("run.failed",))
    third = await add_run(suite, status=RunStatus.error, events=("run.error",))
    await add_run(suite, status=RunStatus.cancelled, events=("run.cancelled",))  # you did that yourself
    found = await world.ok("GET", "/notifications")
    assert found["unread"] == 3
    assert [(n["kind"], n["run"]["id"], n["unread"]) for n in found["items"]] == [
        ("failed", third, True),
        ("failed", second, True),
        ("completed", first, True),
    ]
    assert found["items"][0]["run"]["suite"]["name"] == "All"

    other = await user(Role.qa, login="bob")
    assert (await other.get("/api/notifications")).json() == {"unread": 0, "items": []}


async def test_reading_them(world: World, add_run: AddRun) -> None:
    suite = await world.suite()
    await add_run(suite, events=("run.passed",))
    [seen] = (await world.ok("GET", "/notifications"))["items"]
    await add_run(suite, events=("run.passed",))  # came after the list was loaded
    await world.ok("POST", "/notifications/read", {"up_to": seen["id"]})
    found = await world.ok("GET", "/notifications")
    assert (found["unread"], [n["unread"] for n in found["items"]]) == (1, [True, False])
    newest = found["items"][0]["id"]
    await world.ok("POST", "/notifications/read", {"up_to": newest})
    await world.ok("POST", "/notifications/read", {"up_to": seen["id"]})  # an older tab
    assert (await world.ok("GET", "/notifications"))["unread"] == 0


async def test_steps_to_review(studio: Studio) -> None:
    await studio.begin(True, True)
    step = await studio.review()
    found = await studio.ok("GET", "/notifications")
    [item] = found["items"]
    assert (item["kind"], item["run"]["id"]) == ("review", step.run_id)
    assert (item["agent"], item["position"]) == ("planner", 1)


async def test_old_ones_are_left_out(world: World, add_run: AddRun) -> None:
    suite = await world.suite()
    await add_run(suite, days_ago=40, events=("run.passed",))
    assert await world.ok("GET", "/notifications") == {"unread": 0, "items": []}
