"""What the pages show: files, the dashboard, and the history of a scenario."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.models import ResultStatus, Run, RunStatus, TestResult
from tests.execute.conftest import World


async def test_browse_the_tests(world: World) -> None:
    sha = await world.push(
        {
            "products/orders/features/a.feature": "Feature: Bestellung ä\n",
            "products/orders-2/secret.md": "of another product",
            "products/orders/big.txt": "x" * 600_000,
        }
    )
    product = f"/products/{world.product_row['id']}"
    tree = await world.ok("GET", f"{product}/tree")
    assert tree == {"ref": "main", "commit_sha": sha, "files": ["big.txt", "features/a.feature"]}
    file = await world.ok("GET", f"{product}/file?path=features/a.feature")
    assert file == {"path": "features/a.feature", "text": "Feature: Bestellung ä\n", "size": 23}
    assert await world.ok("GET", f"{product}/file?path=big.txt") == {
        "path": "big.txt",
        "text": None,
        "size": 600_000,
    }
    for path in ("../orders-2/secret.md", "../../package.json", "features", "nope", "/etc/passwd", ""):
        assert await world.refused("GET", f"{product}/file?path={path}", None, 404)

    await world.push({"products/orders/draft.md": "x"}, branch="draft")
    assert "draft.md" in (await world.ok("GET", f"{product}/tree?ref=draft"))["files"]
    empty = await world.product("empty")
    assert (await world.ok("GET", f"/products/{empty['id']}/tree"))["files"] == []


async def finish(world: World, run: Any, status: RunStatus, minutes: int = 0, **totals: int) -> None:
    async with world.app.state.db.begin() as session:
        row = await session.get_one(Run, run["id"])
        row.status, row.totals = status, {str(s): totals.get(s, 0) for s in ResultStatus}
        row.finished_at = datetime.now(UTC) + timedelta(minutes=minutes)


async def test_dashboard(world: World) -> None:
    assert await world.ok("GET", "/dashboard") == []
    one, two = await world.suite(name="One"), await world.suite(name="Two")
    old = await world.start(one)
    await finish(world, old, RunStatus.failed, failed=9)
    new = await world.start(one)
    await finish(world, new, RunStatus.passed, passed=3, flaky=1, skipped=5)
    failed = await world.start(two)
    await finish(world, failed, RunStatus.failed, 1, passed=1, failed=2)
    # These say nothing about the product
    await finish(world, await world.start(two), RunStatus.cancelled, failed=1)
    await world.start(two)
    [cell] = await world.ok("GET", "/dashboard")
    assert cell["product_id"] == world.product_row["id"] and cell["environment_id"] == world.qa["id"]
    assert (cell["passed"], cell["failed"], cell["errors"], cell["last_run_id"]) == (5, 2, 0, failed["id"])

    await finish(world, await world.start(two), RunStatus.error)
    [cell] = await world.ok("GET", "/dashboard")
    assert (cell["passed"], cell["failed"], cell["errors"]) == (4, 0, 1)
    wrong = await world.ok("GET", "/runs?status=failed&status=error")
    assert [r["status"] for r in wrong] == ["error", "failed", "failed"]


async def test_history_of_a_scenario(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(world.app.state.settings, "max_active_runs_per_user", 30)
    suite = await world.suite()
    uat = await world.environment("uat")
    await world.settings({"base_url": "http://localhost:9"}, environment=uat)
    runs = [await world.start(suite) for _ in range(23)] + [
        await world.start(suite, environment_id=uat["id"])
    ]
    async with world.app.state.db.begin() as session:
        for index, run in enumerate(runs):
            for name in ("create", "other"):
                session.add(
                    TestResult(
                        run_id=run["id"],
                        project="api",
                        feature_path="products/orders/features/a.feature",
                        feature_name="A",
                        scenario_name=name,
                        tags=[],
                        status=ResultStatus.failed if index % 2 else ResultStatus.passed,
                        duration_ms=index,
                        retries=0,
                        attachments=[],
                    )
                )
    rows = await world.ok("GET", f"/runs/{runs[5]['id']}/results")
    create = next(r for r in rows if r["scenario_name"] == "create")
    history = await world.ok("GET", f"/runs/{runs[5]['id']}/results/{create['id']}/history")
    assert [h["run_id"] for h in history] == [r["id"] for r in runs[22:2:-1]]  # 20, the newest first
    assert history[0]["status"] == "passed" and history[0]["duration_ms"] == 22
    await world.refused("GET", f"/runs/{runs[4]['id']}/results/{create['id']}/history", None, 404)


async def test_wrong_filters(world: World) -> None:
    await world.refused("GET", "/runs?status=nope", None, 422)
