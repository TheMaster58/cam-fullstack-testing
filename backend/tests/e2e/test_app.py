"""A person's way through the app: the built pages, the API, a worker and a browser."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.conftest import Serve
from tests.e2e.journeys import add_pages, run_journey
from tests.execute.conftest import World
from tests.fixtures.sut import Sut

pytestmark = pytest.mark.browser


async def test_from_a_new_suite_to_a_screenshot(
    world: World, sut: Sut, serve: Serve, pages: Path, node_modules: Path, tmp_path: Path
) -> None:
    web = await world.service(world.product_row, "shop", "web")
    await world.settings({"base_url": sut.url}, service=web)
    await world.feature(
        """
        Scenario: The shop opens
          Given I open "/"
          Then I should see the heading "Please sign in"

        Scenario: The shop greets me
          Given I open "/"
          Then I should see the heading "Goodbye"
        """,
        tags="@ui @smoke",
    )
    add_pages(world.app, pages)
    async with world.worker():
        report = await run_journey("journey.mjs", world, serve, node_modules, tmp_path)
    assert report == {"screenshot": True, "problems": []}
