"""Restarting any container at any time leaves no run stuck.

Starts a second copy of the app, with its own name, ports and volumes, next to the local GitLab. It takes
several minutes. Before it:

docker compose --profile gitlab up -d gitlab
docker compose build api worker-tests
uv run pytest -m containers
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import subprocess
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet

from app.git_host.gitlab import GitLabHost
from app.scripts import local_gitlab
from tests.generate.conftest import Studio
from tests.git_host.conftest import gitlab_admin, gitlab_project

__all__ = ["gitlab_admin", "gitlab_project"]
pytestmark = pytest.mark.containers
ROOT = Path(__file__).parents[3]
API_PORT, WEB_PORT = "18000", "18088"
SERVICES = ("postgres", "redis", "api", "worker-tests", "worker-agents")
SIGN_IN = """
import asyncio
from redis.asyncio import Redis
from sqlalchemy.dialects.postgresql import insert
from app.auth.crypto import TokenCipher
from app.auth.sessions import SessionStore
from app.config import get_settings
from app.db import Database
from app.models import User
async def main():
    s = get_settings()
    token = TokenCipher(s.cam_secret_key.get_secret_value()).encrypt("gho_scripted")
    values = dict(github_id=1, login="ada", role="admin", token_ciphertext=token)
    async with Database(s.database_url.get_secret_value()).begin() as db:
        query = insert(User).values(**values).on_conflict_do_update(index_elements=["github_id"], set_=values)
        user_id = await db.scalar(query.returning(User.id))
    redis = Redis.from_url(s.redis_url.get_secret_value(), decode_responses=True)
    print(await SessionStore(redis).create(user_id))
asyncio.run(main())
"""
LOOK_AROUND = """
import asyncio
import asyncpg
from redis.asyncio import Redis
from redis.exceptions import RedisError
async def main():
    for password in (None, "postgres", "redis"):
        try:
            await Redis(host="redis", password=password).ping()
            print("redis", password)
        except RedisError:
            pass
        try:
            await asyncpg.connect(host="postgres", user="postgres", password=password or "", database="app")
            print("postgres", password)
        except asyncpg.PostgresError:
            pass
    print("done")
asyncio.run(main())
"""


class Stack(Studio):
    """The app in containers. Everything goes through its API, which may be away for a moment."""

    env: dict[str, str]

    def compose(self, *args: str, text: str | None = None) -> str:
        files = ["-f", "docker-compose.yml", "-f", "backend/tests/operation/compose.yaml"]
        command = ["docker", "compose", "-p", "cft-restart-test", *files, *args]
        done = subprocess.run(
            command, cwd=ROOT, env=self.env, input=text, capture_output=True, encoding="utf-8", timeout=200
        )
        assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
        return done.stdout

    async def sign_in(self) -> None:
        sid = await asyncio.to_thread(self.compose, "exec", "-T", "api", "python", "-", text=SIGN_IN)
        self.client.cookies.set("cft_session", sid.strip().splitlines()[-1])

    async def get(self, path: str) -> Any:
        """None while the app is not back yet."""
        try:
            response = await self.client.get(f"/api{path}")
        except httpx.HTTPError:
            return None
        if response.status_code == 401:  # Redis had the sessions
            await self.sign_in()
        return response.json() if response.is_success else None

    async def reached(self, run_id: int, *statuses: str, timeout_s: float) -> str:
        started = time.monotonic()
        async with asyncio.timeout(timeout_s):
            while (run := await self.get(f"/runs/{run_id}")) is None or run["status"] not in statuses:  # noqa: ASYNC110
                await asyncio.sleep(0.5)
        took = time.monotonic() - started
        print(f"  run #{run_id} is {run['status']} after {took:.0f} s: {run['error']}")
        return str(run["status"])

    async def approve(self, run_id: int) -> None:
        [step] = await self.ok("GET", f"/runs/{run_id}/steps")
        details = await self.ok("GET", f"/steps/{step['id']}")
        await self.ok("POST", f"/steps/{step['id']}/merge", {"head_sha": details["mr"]["sha"]})


@pytest.fixture
async def stack(
    tmp_path: Path,
    gitlab_project: local_gitlab.Project,
) -> AsyncIterator[Stack]:
    project = gitlab_project
    settings = {
        "CAM_SECRET_KEY": Fernet.generate_key().decode(),
        "GITHUB_CLIENT_ID": "none",
        "GITHUB_CLIENT_SECRET": "none",
        "GITHUB_OAUTH_CALLBACK_URL": f"http://localhost:{API_PORT}/api/auth/callback",
        "ADMIN_GITHUB_LOGINS": "ada",
        "GITLAB_URL": "http://gitlab:8929",
        "GITLAB_PROJECT": project.path,
        "GITLAB_TOKEN": project.token,
        "GITLAB_POLL_INTERVAL_S": "2",
    }
    env_file = tmp_path / "stack.env"
    env_file.write_text("".join(f"{name}={value}\n" for name, value in settings.items()))
    origin = {"Origin": f"http://localhost:{WEB_PORT}"}
    async with (
        httpx.AsyncClient(base_url=f"http://localhost:{API_PORT}", headers=origin, timeout=60) as client,
        httpx.AsyncClient(timeout=30) as http,
    ):
        stack = Stack(client, None, tmp_path)
        stack.agents = {}
        stack.env = os.environ | {
            "API_PORT": API_PORT,
            "WEB_PORT": WEB_PORT,
            "POSTGRES_PASSWORD": secrets.token_hex(16),
            "REDIS_PASSWORD": secrets.token_hex(16),
            "CFT_TEST_ENV_FILE": env_file.as_posix(),
        }
        try:
            await asyncio.to_thread(stack.compose, "up", "-d", "--no-build", "--wait", *SERVICES)
            await stack.sign_in()
            host: Any = GitLabHost(http, project.url, project.path, project.token)
            await stack.create(host)
            await stack.feature(
                """
                Scenario: slow
                  Given ten seconds have passed
                """,
                steps="""
                Given("ten seconds have passed", async () => {
                  await new Promise((done) => setTimeout(done, 10_000));
                });
                """,
            )
            await stack.begin(True)
            yield stack
        finally:
            logs = await asyncio.to_thread(stack.compose, "logs", "--no-color", "--no-log-prefix")
            (tmp_path / "containers.log").write_text(logs, "utf-8")
            await asyncio.to_thread(stack.compose, "down", "--volumes", "--timeout", "5")


async def test_no_run_is_stuck(stack: Stack) -> None:
    # Tests run before anybody has reviewed them. With our Redis, they could sign in as an admin.
    for worker in ("worker-tests", "worker-agents"):
        python = ("exec", "-T", "-u", "pwuser", worker, "python", "-")
        assert (await asyncio.to_thread(stack.compose, *python, text=LOOK_AROUND)).split() == ["done"]

    rounds = [
        ("restart", ["worker-tests", "worker-agents"]),
        ("kill", ["worker-tests", "worker-agents"]),
        ("kill", ["api"]),
        ("kill", ["redis"]),
        ("kill", ["postgres"]),
    ]
    for how, containers in rounds:
        print(f"\n{how} {', '.join(containers)}")
        tests = (await stack.start(stack.suite_row))["id"]
        agents = await stack.generate()
        for run_id in (tests, agents):
            await stack.reached(run_id, "running", timeout_s=30)
        await asyncio.sleep(3)
        await asyncio.to_thread(stack.compose, how, *containers)
        if how == "kill":
            await asyncio.to_thread(stack.compose, "start", *containers)

        # A dead worker is noticed after a minute
        await stack.reached(tests, "passed", "failed", "error", timeout_s=120)
        if await stack.reached(agents, "awaiting_review", "error", timeout_s=120) == "error":
            [step] = await stack.ok("GET", f"/runs/{agents}/steps")
            await stack.ok("POST", f"/steps/{step['id']}/rerun", {"feedback": None, "fresh": False})
        # and everything still works
        again = (await stack.start(stack.suite_row))["id"]
        await stack.reached(agents, "awaiting_review", timeout_s=60)
        await stack.approve(agents)
        await stack.reached(agents, "completed", timeout_s=30)
        await stack.reached(again, "passed", timeout_s=60)

    for line in (
        await asyncio.to_thread(stack.compose, "logs", "--no-log-prefix", "worker-tests")
    ).splitlines():
        json.loads(line)  # one object per line, also for errors
