"""The browser of the agents, as the seed sets it up. See also tests/execute/test_worker_image.py."""

import json
import subprocess
from pathlib import Path

import pytest

from app.scripts.seed import MCP_TOOLS

BACKEND = Path(__file__).parents[2]


@pytest.mark.image
def test_playwright_mcp_starts_signed_in_and_without_our_rights() -> None:
    script = Path(__file__).with_name("browser_in_worker_image.py")
    done = subprocess.run(
        [
            *("docker", "run", "--rm", "--init", "--shm-size=1g"),
            *("-v", f"{BACKEND / 'app'}:/app/app:ro", "-v", f"{script}:/check/check.py:ro"),
            *("--entrypoint", "python", "cam-fullstack-testing-worker", "/check/check.py"),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    seen = json.loads(done.stdout.splitlines()[-1])
    assert set(MCP_TOOLS) <= set(seen["tools"])
    assert 'heading "Welcome ada"' in seen["page"]
    assert "blocked" in seen["local_file"]
    assert seen["as_root"] is False
