"""Runs as root inside of the worker's image, started by test_worker_image.py."""

import asyncio
import json
import os
import shutil
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

sys.path.insert(0, "/app")

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from app import mcp_wrapper
from app.environments import ResolvedService
from app.models import AuthType, ServiceKind
from app.node_modules import install
from app.playwright_runner import give_to_test_user, sign_in, test_user
from app.scripts.seed import MCP_ARGS

WORK, PRIVATE = Path("/data/run/work"), Path("/data/run/private")
LOGIN = """
export async function login(page: import("@playwright/test").Page, { user, password }: { user: string; password: string }) {
  await page.goto(`/login?${user}:${password}`);
}
"""


class Site(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        if self.path == "/login?ada:pw":
            self.send_header("Set-Cookie", "session=ada; HttpOnly; Path=/")
        self.end_headers()
        name = "Welcome ada" if "session=ada" in self.headers.get("Cookie", "") else "Please sign in"
        self.wfile.write(f"<h1>{name}</h1>".encode())

    def log_message(self, *args: Any) -> None: ...


async def main() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    shutil.copytree("/app/artifacts_template", WORK)
    (WORK / "products/shop").mkdir()
    (WORK / "products/shop/login.ts").write_text(LOGIN)
    snapshots = WORK / ".playwright-mcp"
    snapshots.mkdir()
    give_to_test_user(snapshots)
    PRIVATE.mkdir()
    folder = PRIVATE / "x"
    folder.mkdir()
    packages = await install(WORK, Path("/opt/node_modules"), asyncio.Event(), user=test_user())
    state = await sign_in(
        WORK, folder, packages,
        product="shop", environment="qa",
        services=[ResolvedService("web", ServiceKind.web, url, AuthType.ui_login, None)],
        env={"UI_USER": "ada", "UI_PASSWORD": "pw"},
        timeout_s=60, cancel=asyncio.Event(),
    )  # fmt: skip
    assert isinstance(state, dict), state
    file = PRIVATE / "state.json"
    file.write_text(json.dumps(state))
    file.chmod(0o600)
    give_to_test_user(file)

    command, args = mcp_wrapper.wrap("playwright-mcp", MCP_ARGS, [])
    params = StdioServerParameters(command=command, args=args, cwd=WORK, env=dict(os.environ))
    async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
        await client.initialize()
        tools = [tool.name for tool in (await client.list_tools()).tools]
        await client.call_tool("browser_navigate", {"url": url})
        page = await client.call_tool("browser_snapshot", {})
        local = await client.call_tool("browser_navigate", {"url": "file:///etc/passwd"})
    owners = {path.stat().st_uid for path in snapshots.iterdir()}
    print(json.dumps({
        "tools": tools,
        "page": page.content[0].text,  # type: ignore[union-attr]
        "local_file": local.content[0].text,  # type: ignore[union-attr]
        "as_root": 0 in owners or not owners,
    }))  # fmt: skip


asyncio.run(main())
