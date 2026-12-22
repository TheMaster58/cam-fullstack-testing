"""Runs the Playwright tests of one product. Test code is not trusted: see `_Copy`."""

from __future__ import annotations

import asyncio
import json
import os
import re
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
NO_SCENARIOS = "No scenario has the tags and the kind of this suite"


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


def give_to_test_user(path: Path) -> None:
    if user := test_user():
        shutil.chown(path, user, user)


class _Copy:
    """Runs programs of the test repository in a copy without Git data.

    They get only the variables given here, and in the worker's container they run as a user who cannot
    read our settings.
    """

    def __init__(
        self,
        workdir: Path,
        folder: Path,
        node_modules: Path,
        *,
        product: str,
        environment: str,
        services: Sequence[ResolvedService],
        env: Mapping[str, str],
        timeout_s: float,
        cancel: asyncio.Event,
        on_line: Callable[[str], None],
    ) -> None:
        self.tests, self.output, self._temp = folder / "tests", folder / "output", folder / "tmp"
        self.user = test_user()
        self._workdir, self._node_modules, self._services = workdir, node_modules, services
        self._services_file = folder / "services.json"
        self._cancel, self._on_line = cancel, on_line
        known = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": f"/home/{self.user}" if self.user else os.environ.get("HOME", ""),
            "TMPDIR": str(self._temp),
            "FORCE_COLOR": "0",
            "PRODUCT": product,
            "CFT_ENV": environment,
            "CFT_SERVICES": str(self._services_file),
            "CFT_OUTPUT_DIR": str(self.output),
        }
        if browsers := os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
            known["PLAYWRIGHT_BROWSERS_PATH"] = browsers
        self._env = {**env, **known}
        self._until = time.monotonic() + timeout_s

    async def __aenter__(self) -> _Copy:
        await asyncio.to_thread(_prepare, self._workdir, self.tests, self.output, self._temp, self.user)
        link(self._node_modules, self.tests / "node_modules")
        self._services_file.write_text(json.dumps({s.name: _describe(s) for s in self._services}), "utf-8")
        return self

    async def __aexit__(self, *_: object) -> None:
        unlink(self.tests / "node_modules")

    async def node(self, script: str, *args: str, limit_s: float) -> ProcResult:
        # Not through npx, which would not pass on the signal to stop
        return await run_process(
            [shutil.which("node") or "node", f"node_modules/{script}", *args],
            cwd=self.tests,
            env=self._env,
            timeout_s=max(min(limit_s, self._until - time.monotonic()), 0),
            cancel=self._cancel,
            on_line=self._on_line,
            user=self.user,
        )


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
    files: Sequence[str] = (),
    grep: str | None = None,
) -> PlaywrightResult:
    """Tests the code in `workdir`, as described at `_Copy`. Reports are in `folder`/output afterwards.

    `files` are feature files, or folders of them. `grep` is a regular expression for titles and tags.
    """
    if not (workdir / "products" / product / "features").is_dir():
        problem = f"There are no tests in products/{product}/features in this version"
        return PlaywrightResult(RunStatus.error, problem)
    progress: list[dict[str, Any]] = []

    def line(text: str) -> None:
        if event := read_progress(text):
            progress.append(event)
        on_line(text)

    async with _Copy(
        workdir,
        folder,
        node_modules,
        product=product,
        environment=environment,
        services=services,
        env=env,
        timeout_s=timeout_s,
        cancel=cancel,
        on_line=line,
    ) as copy:
        generated = await copy.node(
            "playwright-bdd/dist/cli/index.js", *_tag_options(tags), limit_s=_BDDGEN_S
        )
        if generated.stopped or generated.code != 0:
            return _broken(generated, timeout_s, "The tests could not be prepared")
        # Files come first: the template would take them for more projects.
        chosen = [_as_pattern(file) for file in files]
        chosen += [f"--project={name}" for name in projects] + ([f"--grep={grep}"] if grep else [])
        done = await copy.node("@playwright/test/cli.js", "test", *chosen, limit_s=timeout_s)
        return _judge(done, copy.output, progress, timeout_s)


async def check_gherkin(
    workdir: Path,
    folder: Path,
    node_modules: Path,
    *,
    product: str,
    environment: str,
    services: Sequence[ResolvedService],
    env: Mapping[str, str],
    cancel: asyncio.Event,
) -> str | None:
    """Why Playwright could not start these tests, such as a step without code. None: all is well."""
    async with _Copy(
        workdir,
        folder,
        node_modules,
        product=product,
        environment=environment,
        services=services,
        env=env,
        timeout_s=_BDDGEN_S,
        cancel=cancel,
        on_line=lambda _: None,
    ) as copy:
        done = await copy.node("playwright-bdd/dist/cli/index.js", limit_s=_BDDGEN_S)
        if done.stopped or done.code != 0:
            return _broken(done, _BDDGEN_S, "The tests could not be prepared").problem
    return None


_SIGN_IN = {
    "cft-sign-in.config.ts": """
import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "./cft-sign-in",
  globalSetup: ["./common/login.ts", "./cft-sign-in.ts"],
  reporter: "line",
});
""",
    "cft-sign-in.ts": """
import { copyFileSync, writeFileSync } from "node:fs";
export default function keep() {
  const { CFT_LOGIN_SESSION, CFT_LOGIN_ERROR, CFT_OUTPUT_DIR } = process.env;
  if (CFT_LOGIN_SESSION) copyFileSync(CFT_LOGIN_SESSION, `${CFT_OUTPUT_DIR}/session.json`);
  else writeFileSync(`${CFT_OUTPUT_DIR}/problem.txt`, CFT_LOGIN_ERROR ?? "there was nothing to sign in to");
}
""",
    # Playwright signs in only if there is a test.
    "cft-sign-in/any.spec.ts": 'import { test } from "@playwright/test";\ntest("any", () => {});\n',
}


async def sign_in(
    workdir: Path,
    folder: Path,
    node_modules: Path,
    *,
    product: str,
    environment: str,
    services: Sequence[ResolvedService],
    env: Mapping[str, str],
    timeout_s: float,
    cancel: asyncio.Event,
) -> dict[str, Any] | str:
    """Runs the product's login.ts like tests do. Returns the browser's session, or why there is none."""
    async with _Copy(
        workdir,
        folder,
        node_modules,
        product=product,
        environment=environment,
        services=services,
        env=env,
        timeout_s=timeout_s,
        cancel=cancel,
        on_line=lambda _: None,
    ) as copy:
        for name, text in _SIGN_IN.items():
            file = copy.tests / name
            file.parent.mkdir(exist_ok=True)
            file.write_text(text, "utf-8")
        done = await copy.node(
            "@playwright/test/cli.js", "test", "--config=cft-sign-in.config.ts", limit_s=timeout_s
        )
        session = _read_small(copy.output / "session.json")
        try:
            state = json.loads(session) if session else None
        except (ValueError, RecursionError):
            state = None
        if isinstance(state, dict) and isinstance(state.get("cookies"), list):
            return state
        if done.stopped:
            return "it took too long" if done.stopped == "timeout" else "it was cancelled"
        problem = _read_small(copy.output / "problem.txt")
        return problem.decode("utf-8", "replace") if problem else done.tail


def _read_small(file: Path, limit: int = 5_000_000) -> bytes | None:
    """Test code can put anything there."""
    if file.is_symlink() or not file.is_file() or file.stat().st_size > limit:
        return None
    return file.read_bytes()


def _as_pattern(file: str) -> str:
    """Playwright compares regular expressions with the names of the generated files."""
    return re.sub(r"([.*+?^${}()|\[\]\\])", r"\\\1", file)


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
    ignored = shutil.ignore_patterns(
        ".git", "node_modules", ".features-gen", "test-results", ".playwright-mcp"
    )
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
        return PlaywrightResult(RunStatus.error, NO_SCENARIOS)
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
