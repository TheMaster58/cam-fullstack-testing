"""Commands that can be stopped, with everything they have started."""

import asyncio
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from app.proc import ProcResult, run_process

posix = pytest.mark.skipif(sys.platform == "win32", reason="Windows has neither signals nor /proc")


async def run(code: str, folder: Path, **options: Any) -> tuple[ProcResult, list[str]]:
    lines: list[str] = []
    defaults: dict[str, Any] = {"env": {}, "timeout_s": 20, "cancel": asyncio.Event(), "stop_grace_s": 0.5}
    result = await run_process(
        [sys.executable, "-u", "-c", code], cwd=folder, on_line=lines.append, **defaults | options
    )
    return result, lines


async def test_output_and_exit_code(tmp_path: Path) -> None:
    code = "import sys; print('eins\\nzwei'); print('schön', file=sys.stderr, end=''); sys.exit(3)"
    result, lines = await run(code, tmp_path, env={"PYTHONIOENCODING": "utf-8"})
    assert (result.code, result.stopped) == (3, None)
    assert lines == ["eins", "zwei", "schön"]
    assert result.tail == "eins\nzwei\nschön"


async def test_nothing_is_inherited(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_PASSWORD", "top-secret")
    _, lines = await run("import os; print(sorted(os.environ))", tmp_path, env={"GIVEN": "1"})
    assert "GIVEN" in lines[0] and "DATABASE_PASSWORD" not in lines[0]


async def test_huge_lines_do_not_fill_the_memory(tmp_path: Path) -> None:
    _, lines = await run("print('x' * 3_000_000); print('end')", tmp_path)
    assert lines[-1] == "end"
    assert max(map(len, lines)) <= 10_000


CHILD_WRITES = """
import subprocess, sys, time
subprocess.Popen([sys.executable, "-c", '''
import time
while True:
    open("alive", "a").write("x"); time.sleep(0.05)
'''], {detached})
print("started", flush=True)
time.sleep({parent_s})
"""


async def child_is_dead(folder: Path) -> bool:
    file = folder / "alive"
    before = file.stat().st_size if file.exists() else 0
    await asyncio.sleep(0.4)
    return (file.stat().st_size if file.exists() else 0) == before


@pytest.mark.parametrize("why", ["timeout", "cancel"])
async def test_stops_the_whole_tree(tmp_path: Path, why: str) -> None:
    cancel = asyncio.Event()
    if why == "cancel":
        asyncio.get_running_loop().call_later(1.5, cancel.set)
    started = time.monotonic()
    result, lines = await run(
        CHILD_WRITES.format(detached="", parent_s=60),
        tmp_path,
        cancel=cancel,
        timeout_s=1.5 if why == "timeout" else 30,
    )
    assert result.stopped == why and lines[0] == "started"
    assert time.monotonic() - started < 10
    assert (tmp_path / "alive").exists() and await child_is_dead(tmp_path)


@posix
async def test_a_detached_child_does_not_survive(tmp_path: Path) -> None:
    """Playwright starts browsers in a session of their own. The child also keeps our pipe open."""
    code = CHILD_WRITES.format(detached="start_new_session=True", parent_s=0.5)
    result, _ = await asyncio.wait_for(run(code, tmp_path), 10)
    assert result.code == 0
    assert (tmp_path / "alive").exists() and await child_is_dead(tmp_path)


@posix
async def test_it_may_finish_its_work_before_it_is_stopped(tmp_path: Path) -> None:
    code = """
import time
try:
    print("ready"); time.sleep(60)
except KeyboardInterrupt:
    print("report written")
"""
    _, lines = await run(code, tmp_path, timeout_s=1, stop_grace_s=5)
    assert lines == ["ready", "report written"]


async def test_our_own_end_stops_it(tmp_path: Path) -> None:
    task = asyncio.create_task(run(CHILD_WRITES.format(detached="", parent_s=60), tmp_path))
    async with asyncio.timeout(10):
        while not (tmp_path / "alive").exists():  # noqa: ASYNC110
            await asyncio.sleep(0.05)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert await child_is_dead(tmp_path)
