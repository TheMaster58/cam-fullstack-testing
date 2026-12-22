"""An admin builds a prompt, two agents and a pipeline in the browser."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.conftest import Serve
from tests.e2e.journeys import add_pages, run_journey
from tests.execute.conftest import World

pytestmark = pytest.mark.browser


async def test_build_a_pipeline_in_the_browser(
    world: World, serve: Serve, pages: Path, node_modules: Path, tmp_path: Path
) -> None:
    await world.ok("POST", "/prompts", {"name": "mixed-lines", "content": "one\r\ntwo\nthree"})
    add_pages(world.app, pages)

    report = await run_journey("configuration.mjs", world, serve, node_modules, tmp_path)

    assert report == {"problems": []}
    [row] = await world.ok("GET", "/pipelines")
    assert [(step["name"], step["agent_name"], step["requires_approval"]) for step in row["steps"]] == [
        ("Explore", "explorer", False),
        ("Write", "bdd-writer", True),
    ]
    prompts = await world.ok("GET", "/prompts")
    [prompt] = [p for p in prompts if p["name"] == "bdd-writer"]
    versions = (await world.ok("GET", f"/prompts/{prompt['id']}"))["versions"]
    assert [(v["version"], v["content"], v["note"]) for v in versions] == [
        (2, "# Task\nWrite short tests for {input}.", "Shorter tests"),
        (1, "# Task\nWrite tests for {input}.", None),
    ]
    assert prompt["active_version"] == 1
