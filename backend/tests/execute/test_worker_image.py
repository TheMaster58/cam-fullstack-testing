"""Test code must not reach our secrets. Only the worker's image has the user that tests run as.

docker compose build worker-tests, then: uv run pytest -m image
"""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.image
BACKEND = Path(__file__).parents[2]


@pytest.fixture(scope="module")
def seen() -> Any:
    done = subprocess.run(
        [
            *("docker", "run", "--rm", "--init", "--shm-size=1g"),
            *("-e", "DATABASE_URL=top-secret-1", "-e", "CAM_SECRET_KEY=top-secret-2"),
            *("-v", f"{BACKEND / 'app'}:/app/app:ro"),
            *("-v", f"{Path(__file__).with_name('in_worker_image.py')}:/check/check.py:ro"),
            *("--entrypoint", "python", "cam-fullstack-testing-worker", "/check/check.py"),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=170,
    )
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    return json.loads(done.stdout.splitlines()[-1])


def test_local_mcp_servers_run_without_our_rights() -> None:
    """The image starts them with `mcp-wrapper`, which must not depend on the folder it is called in."""
    show = (
        "const fs = require('fs');"
        "const can = (p) => { try { fs.readFileSync(p); return true } catch { return false } };"
        "console.log(JSON.stringify({ user: process.getuid(), groups: process.getgroups(), env: process.env,"
        " readable: ['/proc/1/environ', '/etc/shadow'].filter(can) }))"
    )
    done = subprocess.run(
        [
            *(
                "docker",
                "run",
                "--rm",
                "--init",
                "-w",
                "/tmp",
                "-e",
                "DATABASE_URL=top-secret",
                "-e",
                "GIVEN=1",
            ),
            *("--entrypoint", "mcp-wrapper", "cam-fullstack-testing-worker", "GIVEN", "node", "-e", show),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    seen = json.loads(done.stdout)
    assert seen["user"] != 0 and 0 not in seen["groups"]
    assert seen["readable"] == []
    assert seen["env"].pop("GIVEN") == "1"
    assert seen["env"]["HOME"] == "/home/pwuser"
    assert "top-secret" not in str(seen["env"])


def test_the_image_brings_the_packages(seen: Any) -> None:
    assert seen["installed"] is False


def test_test_code_finds_no_secret(seen: Any) -> None:
    spy = seen["spy"]
    assert spy["user"] != 0
    assert spy["variables"] == ["GIVEN"]
    assert spy["secrets"] == []
    assert spy["processes"] >= 3  # it did look
    assert spy["readable"] == []
    assert spy["writable"] == []


@pytest.mark.parametrize("when", ["left_after_spy", "left_after_cancel"])
def test_nothing_keeps_running(seen: Any, when: str) -> None:
    assert seen["browser_was_open"]
    assert seen[when] == []


def test_a_cancelled_run_keeps_its_results(seen: Any) -> None:
    assert seen["cancelled"] == ["cancelled", {"done": "passed", "open": "not_run"}]
