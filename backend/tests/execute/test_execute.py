"""Whole runs: from the API through the worker and Playwright into the database."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.execute import _Progress
from app.models import RunEvent
from app.redact import Redactor
from app.tokens import Tokens
from tests.conftest import Serve
from tests.execute.conftest import World
from tests.fixtures.sut import PASSWORD, Sut, run_sut
from tests.playwright_probe import open_report

pytestmark = pytest.mark.browser


async def test_all_kinds_of_results(world: World, sut: Sut, serve: Serve, node_modules: Path) -> None:
    await world.settings({"base_url": f"{sut.url}/api"})
    sha = await world.feature(
        """
        @smoke
        Scenario: good
          When I send a GET request to "/public"
          Then the response status should be 200

        Scenario: bad
          When I send a GET request to "/public"
          Then the response status should be 201

        Scenario: shaky
          Given it works the second time

        @skip
        Scenario: left out
          When I send a GET request to "/public"

        Scenario Outline: answers <status>
          When I send a GET request to "/public"
          Then the response status should be <status>
          Examples:
            | status |
            | 200    |
            | 204    |
        """,
        steps="""
        Given("it works the second time", async () => {
          if (test.info().retry === 0) throw new Error("not yet");
        });
        """,
    )
    suite = await world.suite()
    async with world.worker():
        run = await world.finished(await world.start(suite))
        smoke = await world.suite(name="Smoke", tag_expression="@smoke or @skip")
        quick = await world.finished(await world.start(smoke))
        nothing = await world.finished(await world.start(await world.suite(name="N", tag_expression="@nope")))
        no_ui = await world.finished(await world.start(await world.suite(name="UI", kind="ui")))
    assert (run["status"], run["error"], run["commit_sha"]) == ("failed", None, sha)
    assert run["totals"] == {"passed": 2, "failed": 2, "flaky": 1, "skipped": 1, "not_run": 0}
    assert run["started_at"] < run["finished_at"]
    results = await world.results(run)
    assert {name: r["status"] for name, r in results.items()} == {
        "good": "passed",
        "bad": "failed",
        "shaky": "flaky",
        "left out": "skipped",
        "answers 200": "passed",
        "answers 204": "failed",
    }
    bad = results["bad"]
    assert bad["failed_step"] == "Then the response status should be 201"
    assert "expected status 201, got 200" in bad["error_message"]
    assert bad["feature_path"] == "products/orders/features/all.feature"
    [trace] = [a for a in bad["attachments"] if a["name"] == "trace"]
    file = await world.client.get(f"/api/runs/{run['id']}/artifacts/{trace['path']}")
    assert file.content.startswith(b"PK")
    assert "bad" in (await world.client.get(f"/api/runs/{run['id']}/artifacts/log.txt")).text

    events = await world.events(run)
    assert ("tests.begin", {"total": 6}) in events
    ended = {p["title"]: p["status"] for t, p in events if t == "test.end"}
    assert ended["Orders > bad"] == "failed" and len(ended) == 6
    assert events[-1][0] == "run.failed" and events[-1][1]["totals"] == run["totals"]

    assert (quick["status"], quick["totals"]["passed"]) == ("passed", 1)
    for empty in (nothing, no_ui):
        assert empty["status"] == "error" and "No scenario" in empty["error"]
    assert not list(world.app.state.settings.data_dir.glob("execute/runs/*"))

    # The report in a real browser, which gets the login like a person's
    async with serve() as url:
        cookie = next(iter(world.client.cookies.jar))
        shown = await asyncio.to_thread(
            open_report, f"{url}/api/runs/{run['id']}/report", cookie, node_modules
        )
    assert shown == {"details": True, "origin": "null", "cookies": "blocked", "errors": []}


async def test_when_tests_cannot_run(world: World) -> None:
    suite = await world.suite()
    async with world.worker():
        missing = await world.finished(await world.start(suite))
        await world.feature("Scenario: x\n  Given a step that nobody has written")
        undefined = await world.finished(await world.start(suite))
    assert missing["status"] == "error" and "products/orders" in missing["error"]
    assert undefined["status"] == "error"
    assert "a step that nobody has written" in undefined["error"]


SLOW = """
Given("it is quick", async () => {});
Given("it takes forever", async () => { await new Promise((done) => setTimeout(done, 50_000)); });
"""
SLOW_FEATURE = """
Scenario: quick
  Given it is quick
Scenario: endless
  Given it takes forever
"""


@pytest.mark.parametrize("why", ["cancel", "timeout"])
async def test_stopped_runs(world: World, why: str) -> None:
    await world.feature(SLOW_FEATURE, steps=SLOW)
    suite = await world.suite()
    async with world.worker(**({"execute_timeout_s": 12} if why == "timeout" else {})):
        run = await world.start(suite)
        if why == "cancel":
            async with asyncio.timeout(40):
                while not await _quick_is_done(world, run):  # noqa: ASYNC110
                    await asyncio.sleep(0.2)
            await world.ok("POST", f"/runs/{run['id']}/cancel")
        ended = await world.finished(run)
    if why == "cancel":
        assert (ended["status"], ended["error"]) == ("cancelled", None)
    else:
        assert ended["status"] == "error" and "12 s" in ended["error"]
    results = await world.results(run)
    assert results["quick"]["status"] == "passed"  # what is known is kept
    assert results.get("endless", {"status": "not_run"})["status"] == "not_run"
    assert ended["totals"]["passed"] == 1


async def _quick_is_done(world: World, run: Any) -> bool:
    from sqlalchemy import select

    from app.models import RunEvent

    async with world.app.state.db.session() as session:
        types = await session.scalars(select(RunEvent.type).where(RunEvent.run_id == run["id"]))
        return "test.end" in list(types)


async def test_secrets_are_not_stored(world: World, sut: Sut, serve: Serve) -> None:
    sut.token = "token-of-the-service-88"
    await world.secret("ORDERS", "sut-secret")
    await world.secret("PASSWORD_1", PASSWORD)
    await world.settings(
        {
            "base_url": f"{sut.url}/api",
            "auth_type": "client_credentials",
            "token_url": f"{sut.url}/idp/token",
            "client_id": "cft",
            "auth_secret": "ORDERS",
            "env": {"UI_USER": "ada", "UI_PASSWORD": "${secret:PASSWORD_1}"},
        }
    )
    await world.feature(
        """
        Scenario: careless
          Given I am authenticated to "orders-api"
          When I send a GET request to "/echo"
          Then the response status should be 200
          Given somebody prints everything
        """,
        steps="""
        Given("somebody prints everything", async () => {
          const { CFT_API_URL, CFT_RUN_ID, CFT_RUN_KEY, UI_USER, UI_PASSWORD } = process.env;
          const url = `${CFT_API_URL}/internal/runs/${CFT_RUN_ID}/services/orders-api/token`;
          const answer = await fetch(url, { headers: { "X-Run-Key": CFT_RUN_KEY! } });
          const all = `${UI_USER} ${UI_PASSWORD} ${CFT_RUN_KEY} ${(await answer.json()).token}`;
          console.log(`printed ${all}`);
          throw new Error(`thrown ${all}`);
        });
        """,
    )
    state = world.app.state
    async with httpx.AsyncClient() as http, serve() as url, world.worker(internal_api_url=url):
        state.tokens = Tokens(state.db, state.redis, state.secrets, state.cipher, http)  # a real network
        run = await world.finished(await world.start(await world.suite()))
    assert run["status"] == "failed", run
    [result] = (await world.results(run)).values()
    assert "thrown ada *** *** ***" in result["error_message"]
    folder: Path = world.app.state.settings.artifacts_dir / str(run["id"])
    assert "printed ada *** *** ***" in (folder / "report.json").read_text("utf-8")
    stored = str(await world.events(run)) + "".join(
        (folder / name).read_text("utf-8") for name in ("log.txt", "report.json", "junit.xml")
    )
    for value in (PASSWORD, sut.token, "sut-secret"):
        assert value not in stored
    assert await world.app.state.redis.get(f"run-key:{run['id']}") is None


async def test_one_suite_in_two_environments(world: World, sut: Sut, serve: Serve) -> None:
    """Each has its own address, login and token."""
    uat = await world.environment("uat")
    await world.secret("ORDERS", "sut-secret")
    await world.feature(
        """
        Scenario: signed in
          Given I am authenticated to "orders-api"
          When I send a GET request to "/echo"
          Then the response status should be 200
        """
    )
    suite, state = await world.suite(), world.app.state
    with run_sut() as other:
        other.token = "token-of-uat-31c4"
        for environment, server in ((world.qa, sut), (uat, other)):
            login = {"token_url": f"{server.url}/idp/token", "client_id": "cft", "auth_secret": "ORDERS"}
            address = {"base_url": f"{server.url}/api", "auth_type": "client_credentials"}
            await world.settings(address | login, environment=environment)
        async with httpx.AsyncClient() as http, serve() as url, world.worker(internal_api_url=url):
            state.tokens = Tokens(state.db, state.redis, state.secrets, state.cipher, http)
            started = [await world.start(suite, environment_id=e["id"]) for e in (world.qa, uat)]
            runs = [await world.finished(run) for run in started]
        assert [run["status"] for run in runs] == ["passed", "passed"], runs
        # A token of the other environment would have been refused, and a second one fetched
        assert (sut.idp_requests, other.idp_requests) == (1, 1)
    assert runs[0]["commit_sha"] == runs[1]["commit_sha"]


async def test_settings_are_checked_again_at_the_start(world: World) -> None:
    await world.feature("Scenario: x\n  Given it is quick", steps=SLOW)
    suite = await world.suite()
    run = await world.start(suite)
    await world.ok("PUT", f"/environments/{world.qa['id']}", {"name": "QA", "is_production": True})
    await world.ok("PUT", f"/suites/{suite['id']}", {"name": "All", "kind": "api", "destructive": True})
    async with world.worker():
        ended = await world.finished(run)
    assert ended["status"] == "error" and "production" in ended["error"]


async def test_nothing_comes_after_the_end(world: World) -> None:
    """Even if the database was busy when the tests ended."""
    run = await world.start(await world.suite())
    begin, writes = world.app.state.db.begin, 0

    class SlowAtFirst:
        @asynccontextmanager
        async def begin(self) -> AsyncIterator[AsyncSession]:
            nonlocal writes
            writes += 1
            if writes == 1:
                await asyncio.sleep(1)
            async with begin() as session:
                yield session

    async with _Progress(SlowAtFirst(), run["id"], Redactor([])) as progress:  # type: ignore[arg-type]
        progress.line("first")
        while not writes:  # noqa: ASYNC110
            await asyncio.sleep(0.05)
        progress.line("second")
    async with world.app.state.db.session() as session:
        stored = select(RunEvent.payload).where(RunEvent.run_id == run["id"], RunEvent.type == "log")
        logs = (await session.scalars(stored.order_by(RunEvent.id))).all()
    assert [log["text"] for log in logs] == ["first", "second"]
