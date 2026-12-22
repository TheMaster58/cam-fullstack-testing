from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests.e2e.journeys import FRONTEND
from tests.execute.conftest import sut, world
from tests.template.conftest import npm

__all__ = ["pages", "sut", "world"]


@pytest.fixture(scope="session")
def pages(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("pages")
    command = [npm("npx"), "vite", "build", "--logLevel=warn", "--emptyOutDir", f"--outDir={folder}"]
    done = subprocess.run(command, cwd=FRONTEND, capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stdout + done.stderr
    return folder
