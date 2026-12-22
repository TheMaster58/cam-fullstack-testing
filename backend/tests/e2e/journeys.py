"""Serves the built pages like nginx does, and runs a person's way through them in a browser."""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, Response

from tests.conftest import Serve
from tests.execute.conftest import World
from tests.template.conftest import npm

FRONTEND = Path(__file__).parents[3] / "frontend"


def add_pages(app: FastAPI, folder: Path) -> None:
    """What nginx does in production, with the same security policy."""
    policy = re.search(r'Content-Security-Policy "([^"]+)"', (FRONTEND / "nginx.conf").read_text("utf-8"))
    assert policy

    @app.get("/{path:path}", include_in_schema=False)
    async def page(path: str, request: Request) -> Response:
        file = folder / path
        found = file if path and file.is_file() else folder / "index.html"
        return FileResponse(found, headers={"Content-Security-Policy": policy[1]})


async def run_journey(script: str, world: World, serve: Serve, node_modules: Path, shots: Path) -> Any:
    """Runs a script of this folder in a browser where an admin is signed in. Returns what it reports."""
    cookie = next(iter(world.client.cookies.jar))
    async with serve() as url:
        world.app.state.settings.frontend_origin = url
        task: dict[str, Any] = {
            "packages": str(node_modules),
            "url": url,
            "cookie": {"name": cookie.name, "value": cookie.value},
            "shots": str(shots),
        }
        done = await asyncio.to_thread(
            subprocess.run,
            [npm("node"), str(Path(__file__).with_name(script)), json.dumps(task)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=100,
        )
    assert done.returncode == 0, done.stdout + done.stderr
    return json.loads(done.stdout.splitlines()[-1])
