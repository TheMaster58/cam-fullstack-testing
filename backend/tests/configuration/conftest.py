import os
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from app import mcp_wrapper
from app.models import Role
from tests.conftest import AddUser
from tests.setup.conftest import Setup

MCP_SERVER = str(Path(__file__).parents[1] / "fixtures" / "mcp_server.py")


class Config(Setup):
    """Creates agents and what they need through the API, as an admin."""

    async def put(self, path: str, version: str | None, body: Any) -> httpx.Response:
        headers = {"If-Match": version} if version else {}
        return await self.client.put(f"/api{path}", json=body, headers=headers)

    async def prompt(self, name: str = "writer", content: str = "You write tests.") -> Any:
        return await self.ok("POST", "/prompts", {"name": name, "content": content})

    async def skill(self, name: str = "style", **values: Any) -> Any:
        body = {"name": name, "description": "How to write", "content": "Be brief.", **values}
        return await self.ok("POST", "/skills", body)

    async def script(self, name: str = "count", **values: Any) -> Any:
        body = {"name": name, "interpreter": "python", "content": "print(1)", **values}
        return await self.ok("POST", "/scripts", body)

    async def agent(self, name: str = "writer", **values: Any) -> Any:
        return await self.ok("POST", "/agents", {"name": name, **values})

    async def pipeline(self, agent: Any, name: str = "tests", **step: Any) -> Any:
        steps = [{"name": "write", "agent_id": agent["id"], **step}]
        return await self.ok("POST", "/pipelines", {"name": name, "steps": steps})

    async def local_server(self, *args: str, name: str = "echo", **values: Any) -> Any:
        body = {"name": name, "type": "local", "command": sys.executable, "args": [MCP_SERVER, *args]}
        return await self.ok("POST", "/mcp-servers", {**body, **values})


@pytest.fixture
async def config(user: AddUser) -> Config:
    return Config(await user(Role.admin))


@pytest.fixture
def wrapper_on_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """What the worker's image does: the wrapper is a command."""
    folder, source = tmp_path / "bin", mcp_wrapper.__file__
    folder.mkdir()
    if sys.platform == "win32":
        (folder / f"{mcp_wrapper.COMMAND}.cmd").write_text(f'@"{sys.executable}" -I "{source}" %*\n')
    else:
        file = folder / mcp_wrapper.COMMAND
        file.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I "{source}" "$@"\n')
        file.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
