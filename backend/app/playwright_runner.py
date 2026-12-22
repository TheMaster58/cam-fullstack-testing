"""Runs the Playwright tests of one product. Test code is not trusted: see `run_playwright`."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.environments import ResolvedService
from app.models import ResultStatus, RunStatus
from app.node_modules import link, unlink
from app.proc import ProcResult, run_process
from app.report import ScenarioResult, from_progress, parse_report

PROGRESS = "::cft::"
_BDDGEN_S = 120


@dataclass(frozen=True)
class PlaywrightResult:
    status: RunStatus  # passed, failed, error or cancelled
    problem: str | None = None  # why it is an error
    results: list[ScenarioResult] = field(default_factory=list)

    @property
    def totals(self) -> dict[str, int]:
        counts = Counter(r.status for r in self.results)
        return {str(status): counts[status] for status in ResultStatus}


def test_user() -> str | None:
    """Who tests run as. Only root can switch, which the worker is in its container."""
    return "pwuser" if sys.platform != "win32" and os.geteuid() == 0 else None


async def run_playwright(
    workdir: Path,
    folder: Path,
    node_modules: Path,
    *,
    product: str,
    environment: str,
    services: Sequence[ResolvedService],
    env: Mapping[str, str],
    projects: Sequence[str],
    tags: str,
    timeout_s: float,
    cancel: asyncio.Event,
    on_line: Callable[[str], None],
) -> PlaywrightResult:
    """Tests the code in `workdir`. Reports are in `folder`/output afterwards.

    The tests run in a copy without Git data, get only the variables given here, and in the worker's
    container they run as a user who cannot read our settings.
    """
    if not (workdir / "products" / product / "features").is_dir():
        problem = f"There are no tests in products/{product}/features in this version"
        return PlaywrightResult(RunStatus.error, problem)
    tests, output, temp = folder / "tests", folder / "output", folder / "tmp"
    user = test_user()
    await asyncio.to_thread(_prepare, workdir, tests, output, temp, user)
    link(node_modules, tests / "node_modules")
    services_file = folder / "services.json"
    services_file.write_text(json.dumps({s.name: _describe(s) for s in services}), "utf-8")
    known = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": f"/home/{user}" if user else os.environ.get("HOME", ""),
        "TMPDIR": str(temp),
        "FORCE_COLOR": "0",
        "PRODUCT": product,
        "CFT_ENV": environment,
        "CFT_SERVICES": str(services_file),
        "CFT_OUTPUT_DIR": str(output),
    }
    if browsers := os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        known["PLAYWRIGHT_BROWSERS_PATH"] = browsers
    progress: list[dict[str, Any]] = []

    def line(text: str) -> None:
        if event := read_progress(text):
            progress.append(event)
        on_line(text)

    until = time.monotonic() + timeout_s

    async def node(script: str, *args: str, limit_s: float) -> ProcResult:
        # Not through npx, which would not pass on the signal to stop
        return await run_process(
            [shutil.which("node") or "node", f"node_modules/{script}", *args],
            cwd=tests,
            env={**env, **known},
            timeout_s=max(min(limit_s, until - time.monotonic()), 0),
            cancel=cancel,
            on_line=line,
            user=user,
        )

    try:
        generated = await node("playwright-bdd/dist/cli/index.js", *_tag_options(tags), limit_s=_BDDGEN_S)
        if generated.stopped or generated.code != 0:
            return _broken(generated, timeout_s, "The tests could not be prepared")
        chosen = [f"--project={name}" for name in projects]
        done = await node("@playwright/test/cli.js", "test", *chosen, limit_s=timeout_s)
        return _judge(done, output, progress, timeout_s)
    finally:
        unlink(tests / "node_modules")


def _tag_options(tags: str) -> list[str]:
    return [f"--tags={tags}"] if tags else []


def read_progress(text: str) -> dict[str, Any] | None:
    """An event of the template's progress reporter. Tests can print such lines too."""
    if not text.startswith(PROGRESS):
        return None
    try:
        event = json.loads(text.removeprefix(PROGRESS))
    except ValueError:
        return None
    return event if isinstance(event, dict) and isinstance(event.get("type"), str) else None


def _prepare(workdir: Path, tests: Path, output: Path, temp: Path, user: str | None) -> None:
    ignored = shutil.ignore_patterns(".git", "node_modules", ".features-gen", "test-results")
    shutil.copytree(workdir, tests, symlinks=True, ignore=ignored)
    for folder in (output, temp):
        folder.mkdir()
    if user:
        for folder in (tests, output, temp):
            for path in [folder, *folder.rglob("*")]:
                shutil.chown(path, user, user) if not path.is_symlink() else None


def _describe(service: ResolvedService) -> dict[str, Any]:
    return {
        "kind": service.kind,
        "base_url": service.base_url,
        "auth_type": service.auth_type,
        "problem": service.problem,
    }


def _judge(
    done: ProcResult, output: Path, progress: list[dict[str, Any]], timeout_s: float
) -> PlaywrightResult:
    results = _read_report(output)
    if results is None:
        results = from_progress(progress)
        if not done.stopped:
            return _broken(done, timeout_s, "Playwright did not finish", results)
    if done.stopped:
        return _broken(done, timeout_s, "", results)
    statuses = {r.status for r in results}
    if ResultStatus.failed in statuses:
        return PlaywrightResult(RunStatus.failed, None, results)
    if not results:
        return PlaywrightResult(RunStatus.error, "No scenario has the tags and the kind of this suite")
    if done.code != 0:
        return _broken(done, timeout_s, "Playwright reported a problem", results)
    if statuses <= {ResultStatus.skipped, ResultStatus.not_run}:
        return PlaywrightResult(RunStatus.error, "All scenarios were skipped", results)
    return PlaywrightResult(RunStatus.passed, None, results)


def _read_report(output: Path) -> list[ScenarioResult] | None:
    file = output / "report.json"
    if file.is_symlink() or not file.is_file():
        return None
    try:
        return parse_report(json.loads(file.read_bytes()), output)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None


def _broken(
    done: ProcResult, timeout_s: float, what: str, results: list[ScenarioResult] | None = None
) -> PlaywrightResult:
    if done.stopped == "cancel":
        return PlaywrightResult(RunStatus.cancelled, None, results or [])
    if done.stopped == "timeout":
        return PlaywrightResult(
            RunStatus.error, f"Stopped, because it took over {timeout_s:g} s", results or []
        )
    log = "\n".join(line for line in done.tail.splitlines() if not line.startswith(PROGRESS))
    errors = [
        str(e.get("message")) for e in map(read_progress, done.tail.splitlines()) if e and "message" in e
    ]
    return PlaywrightResult(RunStatus.error, "\n".join([f"{what}:", *errors, log]).strip(), results or [])
