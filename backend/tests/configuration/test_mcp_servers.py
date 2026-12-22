import asyncio
import contextlib
import json
import os
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import cam
import pytest

from app import discovery, mcp_wrapper
from app.models import Role
from tests.configuration.conftest import Config
from tests.conftest import AddUser

HTTP = {"name": "jira", "type": "http", "url": "https://jira.example/mcp"}


async def test_local_servers_are_always_wrapped(config: Config, app: Any) -> None:
    server = await config.local_server("tools", "a", env={"B": "2", "A": "1"})
    assert (server["command"], server["args"][-2:]) == (sys.executable, ["tools", "a"])  # as it was typed
    async with app.state.db.session() as session:
        row = await session.get(cam.models.McpServer, server["id"])
    assert row.command == mcp_wrapper.COMMAND
    assert row.args[:2] == ["A,B", sys.executable]

    body = {"name": "echo", "type": "local", "command": "npx", "args": ["x"]}
    changed = (await config.put(f"/mcp-servers/{server['id']}", server["updated_at"], body)).json()
    assert (changed["command"], changed["args"], changed["env"]) == ("npx", ["x"], {})


async def test_only_admins_see_the_settings(config: Config, user: AddUser) -> None:
    await config.secret("JIRA")
    headers = {"Authorization": "Bearer ${secret:JIRA}"}
    server = await config.ok("POST", "/mcp-servers", {**HTTP, "headers": headers, "timeout_ms": 5000})
    assert (server["url"], server["headers"], server["timeout_ms"]) == (HTTP["url"], headers, 5000)
    qa = await user(Role.qa)
    for path in ("/api/mcp-servers", f"/api/mcp-servers/{server['id']}"):
        text = (await qa.get(path)).text
        assert "jira" in text and "example" not in text and "secret:" not in text


@pytest.mark.parametrize(
    "values",
    [
        {"env": {"API_TOKEN": "hunter2hunter2"}},
        {"env": {"githubToken": "hunter2hunter2"}},
        {"env": {"SETTING": "ghp_hunter2hunter2hunter2"}},
        {"args": ["--api-key=hunter2hunter2"]},
        {"args": ["--password", "hunter2hunter2"]},
        {"args": ["--header", "X-Api-Key: hunter2hunter2"]},
        {"args": ["-e", "TOKEN=hunter2hunter2"]},
        {**HTTP, "headers": {"Authorization": "Bearer hunter2hunter2"}},
        {**HTTP, "headers": {"X-Other": "Bearer hunter2hunter2"}},
        {**HTTP, "url": "https://jira.example/mcp?api_key=hunter2hunter2"},
        {**HTTP, "url": "https://me:hunter2hunter2@jira.example/mcp"},
    ],
)
async def test_credentials_must_be_secrets(config: Config, values: Any) -> None:
    body = {"name": "s", "type": "local", "command": "npx", **values}
    message = await config.refused("POST", "/mcp-servers", body, 422)
    assert "${secret:" in message and "hunter2" not in message


async def test_what_does_not_look_like_a_credential(config: Config) -> None:
    await config.secret("T")
    env = {"API_TOKEN": "${secret:T}", "MODE": "fast", "EMPTY_KEY": ""}
    args = ["--api-key=${secret:T}", "--token", "${secret:T}", "--max-tokens=5", "--headless", "http://x:80"]
    await config.local_server(name="a", env=env, args=args)
    await config.ok(
        "POST", "/mcp-servers", {**HTTP, "url": "https://${secret:T}.example/mcp?key=${secret:T}"}
    )
    assert "MCP server a" in (await config.ok("GET", "/secrets"))[0]["used_by"]


@pytest.mark.parametrize(
    "values",
    [
        {"type": "local"},
        {"type": "local", "command": " "},
        {"type": "http"},
        {"type": "http", "url": "ftp://x"},
        {"type": "http", "url": "https://x", "headers": {"X-A": "a\nb"}},
        {"type": "http", "url": "https://x", "headers": {"bad name": "a"}},
        {"type": "local", "command": "x", "env": {"A,B": "1"}},
        {"type": "local", "command": "x", "env": {"LD_PRELOAD": "/tmp/x.so"}},  # would run before the switch
        {"type": "local", "command": "x", "timeout_ms": 0},
        {"type": "local", "command": "x", "env": {"A": "${secret:NOPE}"}},
    ],
)
async def test_bad_settings(config: Config, values: Any) -> None:
    await config.refused("POST", "/mcp-servers", {"name": "s", **values}, 422)


async def test_settings_of_the_other_type_are_dropped(config: Config) -> None:
    server = await config.ok(
        "POST", "/mcp-servers", {**HTTP, "command": "npx", "args": ["x"], "env": {"A": "1"}}
    )
    assert (server["command"], server["args"], server["env"]) == (None, [], {})


# --------------------------------------------------------------------------- discovery


@pytest.fixture
async def worker(app: Any, wrapper_on_path: None) -> AsyncIterator[None]:
    stop = asyncio.Event()
    task = asyncio.create_task(
        discovery.serve(app.state.db, app.state.redis, app.state.secrets, stop, timeout_s=8)
    )
    yield
    stop.set()
    await task


async def test_discovery(config: Config, worker: None) -> None:
    await config.secret("GREETING", "hello")
    server = await config.local_server("tools", "b_tool", "a_tool", env={"GREETING": "${secret:GREETING}"})
    assert server["tools"] == []
    path = f"/mcp-servers/{server['id']}"
    found = await config.ok("POST", f"{path}/discover")
    assert [(t["name"], t["description"]) for t in found["tools"]] == [
        ("a_tool", "a_tool hello"),
        ("b_tool", "b_tool hello"),
    ]
    assert found["missing"] == []
    assert (await config.ok("GET", path))["tools"] == found["tools"]

    await config.agent(tools=[{"kind": "mcp", "mcp_server_id": server["id"], "name": "b_tool"}])
    current = await config.ok("GET", path)
    args = [current["args"][0], "tools", "a_tool"]
    body = {"name": "echo", "type": "local", "command": sys.executable, "args": args}
    assert (await config.put(path, current["updated_at"], body)).status_code == 200
    again = await config.ok("POST", f"{path}/discover")
    assert again["missing"] == [{"agent": "writer", "tool": "b_tool"}]


async def test_a_failing_server(config: Config, worker: None) -> None:
    await config.secret("GREETING", "top-secret")
    server = await config.local_server("crash", env={"GREETING": "${secret:GREETING}"})
    message = await config.refused("POST", f"/mcp-servers/{server['id']}/discover", None, 502)
    assert "cannot start" in message and "top-secret" not in message


async def test_a_slow_server_does_not_hold_up_others(config: Config, worker: None) -> None:
    slow, fast = await config.local_server("hang", name="slow"), await config.local_server("tools", "a")
    waiting = asyncio.create_task(config.client.post(f"/api/mcp-servers/{slow['id']}/discover"))
    await asyncio.sleep(0.5)
    await config.ok("POST", f"/mcp-servers/{fast['id']}/discover")
    assert not waiting.done()
    waiting.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await waiting


async def test_a_server_that_never_answers(
    config: Config, worker: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also waits for longer than the 5 seconds after which the Redis client gives up by default."""
    monkeypatch.setattr(discovery, "PICKUP_S", 1)
    server = await config.local_server("hang")
    message = await config.refused("POST", f"/mcp-servers/{server['id']}/discover", None, 502)
    assert "did not answer within 8s" in message


async def test_without_a_worker(config: Config, app: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(discovery, "PICKUP_S", 1)
    server = await config.local_server("tools")
    message = await config.refused("POST", f"/mcp-servers/{server['id']}/discover", None, 503)
    assert "worker" in message
    assert await app.state.redis.llen(discovery.QUEUE) == 0  # it is not done later


async def test_an_unwrapped_server_is_not_started(config: Config, app: Any, worker: None) -> None:
    async with app.state.db.begin() as session:
        row = cam.models.McpServer(name="raw", type="local", command=sys.executable, args=["-c", "0"])
        session.add(row)
    assert "wrapper" in await config.refused("POST", f"/mcp-servers/{row.id}/discover", None, 422)


async def test_discovering_an_unknown_server(config: Config) -> None:
    path = "/mcp-servers/00000000-0000-0000-0000-000000000000/discover"
    await config.refused("POST", path, None, 404)


# --------------------------------------------------------------------------- the wrapper


def test_the_wrapper_passes_on_only_the_servers_own_variables() -> None:
    show = "import os, json; print(json.dumps(dict(os.environ)))"
    command, args = mcp_wrapper.wrap(sys.executable, ["-c", show], {"GIVEN": "1"})
    assert command == mcp_wrapper.COMMAND
    env = {**os.environ, "GIVEN": "1", "DATABASE_URL": "top-secret", "GITLAB_TOKEN": "top-secret"}
    done = subprocess.run(
        [sys.executable, "-I", mcp_wrapper.__file__, *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 0, done.stderr
    seen = json.loads(done.stdout)
    assert seen["GIVEN"] == "1" and seen["PATH"]
    assert "top-secret" not in seen.values()


def test_the_wrapper_reports_an_unknown_command(tmp_path: Path) -> None:
    done = subprocess.run(
        [sys.executable, "-I", mcp_wrapper.__file__, "", "no-such-command"], capture_output=True, text=True
    )
    assert done.returncode == 127
    assert "no-such-command" in done.stderr and "Traceback" not in done.stderr
