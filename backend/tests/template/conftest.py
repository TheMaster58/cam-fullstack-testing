"""Runs the template for real, in copies that share one installed node_modules."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from textwrap import dedent, indent
from typing import Any

import pytest

from tests.fixtures.sut import RUN_KEY, Sut, run_sut

TEMPLATE = Path(__file__).parents[2] / "artifacts_template"


@dataclass
class Outcome:
    code: int
    log: str
    output: Path

    @property
    def tests(self) -> dict[str, tuple[str, str]]:
        """Scenario -> its status and error message."""
        found: dict[str, tuple[str, str]] = {}

        def visit(suite: dict[str, Any]) -> None:
            for spec in suite.get("specs", []):
                [test] = spec["tests"]
                errors = "\n".join(e["message"] for r in test["results"] for e in r["errors"])
                found[spec["title"]] = (test["status"], errors)
            for child in suite.get("suites", []):
                visit(child)

        for suite in json.loads((self.output / "report.json").read_text("utf-8"))["suites"]:
            visit(suite)
        return found

    @property
    def progress(self) -> list[dict[str, Any]]:
        lines = [line for line in self.log.splitlines() if line.startswith("::cft::")]
        return [json.loads(line.removeprefix("::cft::")) for line in lines]


class Project:
    def __init__(self, path: Path, node_modules: Path) -> None:
        self.path = path
        shutil.copytree(
            TEMPLATE, path, ignore=shutil.ignore_patterns("node_modules", "test-results", ".*-gen")
        )
        link(node_modules, path / "node_modules")
        self.output = path.parent / "output"
        self.env: dict[str, str] = {}

    def write(self, file: str, text: str) -> None:
        target = self.path / file
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(dedent(text), "utf-8")

    def feature(self, scenarios: str, *, tags: str = "@api", name: str = "all") -> None:
        body = indent(dedent(scenarios), "  ")
        self.write(f"products/orders/features/{name}.feature", f"{tags}\nFeature: Orders {name}\n{body}")

    def connect(self, sut: Sut, services: dict[str, Any] | None = None) -> None:
        """What CAM Fullstack Testing sets for a run."""
        file = self.path.parent / "services.json"
        file.write_text(json.dumps(services or sut.services()))
        self.env = {
            "PRODUCT": "orders",
            "CFT_ENV": "qa",
            "CFT_SERVICES": str(file),
            "CFT_OUTPUT_DIR": str(self.output),
            "CFT_API_URL": sut.url,
            "CFT_RUN_KEY": RUN_KEY,
            "CFT_RUN_ID": "7",
        }

    def npx(self, *args: str) -> Outcome:
        inherited = {k: v for k, v in os.environ.items() if not k.startswith(("CFT_", "PRODUCT", "CI"))}
        done = subprocess.run(
            [npm("npx"), "--no-install", *args],
            cwd=self.path,
            env=inherited | {"NO_COLOR": "1"} | self.env,
            capture_output=True,
            timeout=120,
        )
        log = (done.stdout + done.stderr).decode("utf-8", "replace")
        return Outcome(done.returncode, log, self.output)

    def run(self, *args: str) -> Outcome:
        generated = self.npx("bddgen")
        assert generated.code == 0, generated.log
        return self.npx("playwright", "test", *args)


def npm(command: str) -> str:
    found = shutil.which(command)
    assert found, f"{command} is missing: install Node.js"
    return found


def link(source: Path, target: Path) -> None:
    if sys.platform == "win32":
        import _winapi  # symbolic links need extra rights on Windows

        _winapi.CreateJunction(str(source), str(target))
    else:
        target.symlink_to(source)


@pytest.fixture(scope="session")
def node_modules() -> Path:
    """Installed once per lockfile, and kept for the next test run."""
    lock = (TEMPLATE / "package-lock.json").read_bytes()
    folder = Path(tempfile.gettempdir()) / f"cft-template-{hashlib.sha256(lock).hexdigest()[:12]}"
    if not (folder / "done").exists():
        folder.mkdir(exist_ok=True)
        for name in ("package.json", "package-lock.json"):
            shutil.copy(TEMPLATE / name, folder)
        subprocess.run([npm("npm"), "ci", "--no-audit", "--no-fund"], cwd=folder, check=True, timeout=300)
        (folder / "done").touch()
    return folder / "node_modules"


@pytest.fixture
def project(tmp_path: Path, node_modules: Path) -> Iterator[Project]:
    project = Project(tmp_path / "project", node_modules)
    yield project
    # Remove the link itself, so that nobody deletes the shared folder through it.
    linked = project.path / "node_modules"
    linked.rmdir() if sys.platform == "win32" else linked.unlink()


@pytest.fixture
def sut() -> Iterator[Sut]:
    with run_sut() as sut:
        yield sut
