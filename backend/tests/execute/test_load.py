"""Many test runs at the same time, with real Playwright processes."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from tests.conftest import Serve
from tests.execute.conftest import World
from tests.fixtures.sut import Sut

pytestmark = pytest.mark.browser
RUNS = 20


async def test_twenty_runs_at_once(
    world: World, sut: Sut, serve: Serve, node_modules: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(world.app.state.settings, "max_active_runs_per_user", RUNS)
    await world.secret("ORDERS", "sut-secret")
    login = {"token_url": f"{sut.url}/idp/token", "client_id": "cft", "auth_secret": "ORDERS"}
    await world.settings({"base_url": f"{sut.url}/api", "auth_type": "client_credentials"} | login)
    await world.feature(
        """
        Scenario Outline: number <n>
          Given I am authenticated to "orders-api"
          When I send a GET request to "/echo"
          Then the response status should be 200

          Examples:
            | n |
            | 1 |
            | 2 |
            | 3 |
        """
    )
    suite = await world.suite()
    runs = await asyncio.gather(*(world.start(suite) for _ in range(RUNS)))
    async with (
        httpx.AsyncClient() as http,
        serve() as url,
        world.worker(concurrency=RUNS, internal_api_url=url),
    ):
        # Really over the network, instead of the fake services
        monkeypatch.setattr(world.app.state.tokens, "_http", http)
        done = await asyncio.gather(*(world.finished(run, 180) for run in runs))
    # Shown if the test fails: why a scenario had to be repeated
    print([r for run in runs for r in (await world.results(run)).values() if r["status"] != "passed"])
    assert [(run["status"], run["totals"]["passed"]) for run in done] == [("passed", 3)] * RUNS
    assert sut.idp_requests == 1  # they share one token
    for run in runs:
        assert len(await world.results(run)) == 3
        assert (await world.events(run))[-1][0] == "run.passed"
