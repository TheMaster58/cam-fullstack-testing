"""A generate run in the browser, from the suite to the tests that were written. Only Copilot and GitLab are
fake."""

from __future__ import annotations

from pathlib import Path

import pytest
from cam.testing import FakeRun

from tests.conftest import Serve
from tests.e2e.journeys import add_pages, run_journey
from tests.execute.conftest import World
from tests.fixtures.sut import Sut
from tests.generate.conftest import Studio, studio

__all__ = ["studio"]
pytestmark = pytest.mark.browser

FEATURE = """@api
Feature: Public page
  Scenario: Everybody can read it
    When I send a GET request to "/public"
    Then the response status should be 200
"""


async def test_from_generate_to_passing_tests(
    studio: Studio,
    sut: Sut,
    serve: Serve,
    pages: Path,
    node_modules: Path,
    tmp_path: Path,
) -> None:
    await studio.settings({"base_url": f"{sut.url}/api"})
    await studio.begin(True, True)
    prompts: list[str] = []

    def plans(text: str) -> object:
        async def planner(run: FakeRun) -> str:
            prompts.append(run.prompt)
            run.write_file("products/orders/plan.md", text)
            run.emit("tool.start", {"id": "1", "tool": "call_api", "arguments": {"path": "/public"}})
            run.emit("tool.end", {"id": "1", "tool": "call_api", "result": "200 OK"})
            run.emit("message", {"text": "I have a plan."})
            return f"# {text}\n\n| Scenario | Tag |\n|---|---|\n| Read it | `@api` |\n"

        return planner

    async def writer(run: FakeRun) -> str:
        run.write_file("products/orders/features/public.feature", FEATURE)
        return "One **feature** with one scenario."

    studio.sdk.script(plans("First plan"), plans("Better plan"), writer)
    add_pages(studio.app, pages)
    async with World.worker(studio), studio.worker():
        report = await run_journey("reviews.mjs", studio, serve, node_modules, tmp_path)
    assert report == {"problems": []}
    assert "Name the risks" in prompts[1]
    files = await studio.content()
    assert files["products/orders/plan.md"] == "Edited in the browser"
    first, second = await studio.steps(await latest_generate_run(studio))
    assert (first.status, first.attempt, first.reviewed_by) == ("merged", 2, "ada")
    assert (second.status, second.reviewed_via) == ("merged", "app")


async def latest_generate_run(studio: Studio) -> int:
    runs = await studio.ok("GET", "/runs")
    return int(next(run["id"] for run in runs if run["kind"] == "generate"))
