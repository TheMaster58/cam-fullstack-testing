"""A person's way through the app: the built pages, the API, a worker and a browser."""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, Response

from tests.conftest import Serve
from tests.execute.conftest import World
from tests.fixtures.sut import Sut
from tests.template.conftest import npm

pytestmark = pytest.mark.browser
FRONTEND = Path(__file__).parents[3] / "frontend"


@pytest.fixture(scope="session")
def pages(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("pages")
    command = [npm("npx"), "vite", "build", "--logLevel=warn", "--emptyOutDir", f"--outDir={folder}"]
    done = subprocess.run(command, cwd=FRONTEND, capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stdout + done.stderr
    return folder


def add_pages(app: FastAPI, folder: Path) -> None:
    """What nginx does in production, with the same security policy."""
    policy = re.search(r'Content-Security-Policy "([^"]+)"', (FRONTEND / "nginx.conf").read_text("utf-8"))
    assert policy

    @app.get("/{path:path}", include_in_schema=False)
    async def page(path: str, request: Request) -> Response:
        file = folder / path
        found = file if path and file.is_file() else folder / "index.html"
        return FileResponse(found, headers={"Content-Security-Policy": policy[1]})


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
    cookie = next(iter(world.client.cookies.jar))
    async with serve() as url, world.worker():
        world.app.state.settings.frontend_origin = url
        task: dict[str, Any] = {
            "packages": str(node_modules),
            "url": url,
            "cookie": {"name": cookie.name, "value": cookie.value},
            "shots": str(tmp_path),
        }
        done = await asyncio.to_thread(
            subprocess.run,
            [npm("node"), str(Path(__file__).with_name("journey.mjs")), json.dumps(task)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=100,
        )
    assert done.returncode == 0, done.stdout + done.stderr
    assert json.loads(done.stdout.splitlines()[-1]) == {"screenshot": True, "problems": []}
