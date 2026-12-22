"""Runs commands that may hang, misbehave, or have to be stopped."""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

_MAX_LINE = 10_000
_TAIL_LINES = 60
_MARKER = "CFT_PROCESS"
# Runs as the user of the processes: root in a container may not read their environment.
_KILL_MARKED = f"""
for round in 1 2 3 4 5 6 7 8 9 10; do
  found=
  for dir in /proc/[0-9]*; do
    if grep -qs "{_MARKER}=$1" "$dir/environ"; then kill -9 "${{dir#/proc/}}" 2>/dev/null; found=1; fi
  done
  [ -z "$found" ] && exit
  sleep 0.05
done
"""


@dataclass(frozen=True)
class ProcResult:
    code: int
    stopped: Literal["timeout", "cancel"] | None
    tail: str  # the last lines of the output


async def run_process(
    cmd: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    timeout_s: float,
    cancel: asyncio.Event,
    on_line: Callable[[str], None],
    user: str | None = None,
    stop_grace_s: float = 10,
) -> ProcResult:
    """Runs a command that gets only `env`, as `user` if one is given.

    After `timeout_s` or when `cancel` is set, it is asked to stop (not on Windows) and may finish its
    work for `stop_grace_s`. At the end nothing that it has started is left.
    """
    marker = uuid4().hex
    identity: dict[str, Any] = {"user": user, "group": user, "extra_groups": []} if user else {}
    if sys.platform != "win32":
        identity["start_new_session"] = True
    tail: deque[str] = deque(maxlen=_TAIL_LINES)

    def line(text: str) -> None:
        tail.append(text)
        on_line(text)

    process = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=cwd,
        env={**_system_env(), **env, _MARKER: marker},
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        **identity,
    )
    assert process.stdout
    reader = asyncio.create_task(_read_lines(process.stdout, line))
    ended, cancelled = asyncio.create_task(_exit(process)), asyncio.create_task(cancel.wait())
    stopped: Literal["timeout", "cancel"] | None = None
    try:
        await asyncio.wait({ended, cancelled}, timeout=timeout_s, return_when=asyncio.FIRST_COMPLETED)
        if not ended.done():
            stopped = "cancel" if cancelled.done() else "timeout"
            if sys.platform != "win32":
                os.killpg(process.pid, signal.SIGINT)
                await asyncio.wait({ended}, timeout=stop_grace_s)
    finally:
        cancelled.cancel()
        await _kill_all(process, marker, identity)
        await ended
        # The end of the output comes when nobody holds the pipe any more.
        await asyncio.wait({reader}, timeout=5)
        reader.cancel()
    assert process.returncode is not None
    return ProcResult(process.returncode, stopped, "\n".join(tail))


async def _exit(process: asyncio.subprocess.Process) -> None:
    """Unlike `process.wait()`, this does not wait for others who hold the output open."""
    while process.returncode is None:  # noqa: ASYNC110
        await asyncio.sleep(0.05)


async def _kill_all(process: asyncio.subprocess.Process, marker: str, identity: dict[str, Any]) -> None:
    if sys.platform == "win32":
        if process.returncode is None:
            command = ["taskkill", "/F", "/T", "/PID", str(process.pid)]
            await asyncio.to_thread(subprocess.run, command, capture_output=True)
        return
    if process.returncode is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    # Browsers and servers run in sessions of their own, but have inherited the marker.
    killer = await asyncio.create_subprocess_exec("sh", "-c", _KILL_MARKED, "sh", marker, **identity)
    await killer.wait()


async def _read_lines(stream: asyncio.StreamReader, on_line: Callable[[str], None]) -> None:
    rest = b""
    skipping = False  # the remainder of a line that is too long
    while chunk := await stream.read(2**16):
        *lines, rest = (rest + chunk).split(b"\n")
        for raw in lines:
            if not skipping:
                on_line(_text(raw))
            skipping = False
        if len(rest) > _MAX_LINE:
            if not skipping:
                on_line(_text(rest))
            rest, skipping = b"", True
    if rest and not skipping:
        on_line(_text(rest))


def _text(raw: bytes) -> str:
    return raw.decode("utf-8", "replace").rstrip("\r").replace("\0", "")[:_MAX_LINE]


def _system_env() -> dict[str, str]:
    """Windows programs do not start without these."""
    if sys.platform != "win32":
        return {}
    names = ("SYSTEMROOT", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "PATHEXT", "COMSPEC")
    return {name: os.environ[name] for name in names if name in os.environ}
