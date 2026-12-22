from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tests.execute.conftest import World
from tests.operation.conftest import AddRun


def day(ago: int) -> str:
    return (datetime.now(UTC) - timedelta(days=ago)).date().isoformat()


async def test_pass_rate_per_day(world: World, add_run: AddRun) -> None:
    suite = await world.suite()
    await add_run(suite, {"A": "passed", "B": "failed", "C": "skipped"}, days_ago=2)
    await add_run(suite, {"A": "passed", "B": "flaky"}, days_ago=2)
    await add_run(suite, {"A": "failed"}, days_ago=0)
    await add_run(suite, {"A": "failed"}, days_ago=31)
    trends = await world.ok("GET", "/trends?days=30")
    assert trends["days"] == [
        {"day": day(2), "runs": 2, "passed": 3, "failed": 1},
        {"day": day(0), "runs": 1, "passed": 0, "failed": 1},
    ]


async def test_flaky_and_slow_scenarios(world: World, add_run: AddRun) -> None:
    suite = await world.suite()
    await add_run(suite, {"A": ("flaky", 100), "B": ("passed", 3000), "C": ("passed", 10)})
    await add_run(suite, {"A": ("flaky", 300), "B": ("flaky", 1000), "C": ("skipped", 0)})
    last = await add_run(suite, {"A": ("passed", 200), "B": ("passed", 2000), "C": ("not_run", 0)})
    trends = await world.ok("GET", "/trends")
    flaky = [(s["scenario_name"], s["flaky"], s["runs"]) for s in trends["flaky"]]
    assert flaky == [("A", 2, 3), ("B", 1, 3)]
    slow = [(s["scenario_name"], s["average_ms"], s["runs"]) for s in trends["slowest"]]
    assert slow == [("B", 2000, 3), ("A", 200, 3), ("C", 10, 1)]  # without those that did not run
    assert trends["slowest"][0]["last_run_id"] == last
    assert trends["slowest"][0]["product"]["slug"] == "orders"


async def test_filters(world: World, add_run: AddRun) -> None:
    uat = await world.environment("uat")
    billing = await world.product("billing")
    suite = await world.suite()
    other = await world.ok("POST", "/suites", {"product_id": billing["id"], "name": "Bills", "kind": "api"})
    await add_run(suite, {"A": "passed"})
    await add_run(suite, {"A": "failed"}, environment=uat)
    await add_run(other, {"A": "failed"})

    async def counts(query: str) -> tuple[int, int]:
        [only] = (await world.ok("GET", f"/trends?{query}"))["days"]
        return only["passed"], only["failed"]

    assert await counts("") == (1, 2)
    assert await counts(f"environment_id={uat['id']}") == (0, 1)
    assert await counts(f"product_id={world.product_row['id']}") == (1, 1)
    assert await counts(f"product_id={world.product_row['id']}&environment_id={world.qa['id']}") == (1, 0)
    assert (await world.client.get("/api/trends?days=0")).status_code == 422
