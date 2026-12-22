#!/opt/venv/bin/python -I
"""Starts a local MCP server as `pwuser`, with only the variables that were set for this server.

Copilot starts MCP servers as its own user and passes on its whole environment. So every local server
is stored as `mcp-wrapper NAMES COMMAND ARGS...`, where NAMES are its variables, separated by commas.

In the worker's image this file is a command. It uses only the standard library.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterable, Sequence

COMMAND = "mcp-wrapper"
USER = "pwuser"
_KEPT = ("PATH", "HOME", "LANG", "LC_ALL", "TZ", "PLAYWRIGHT_BROWSERS_PATH")
_KEPT_ON_WINDOWS = ("SYSTEMROOT", "TEMP", "TMP", "PATHEXT", "USERPROFILE", "APPDATA", "LOCALAPPDATA")


def wrap(command: str, args: Sequence[str], names: Iterable[str]) -> tuple[str, list[str]]:
    """What to store for a server whose own variables are `names`."""
    return COMMAND, [",".join(sorted(names)), command, *args]


def unwrap(args: Sequence[str]) -> tuple[str, list[str]]:
    """The command and arguments that were given to `wrap`."""
    return args[1], list(args[2:])


def main(names: str, *cmd: str) -> int:
    kept = [*_KEPT, *(_KEPT_ON_WINDOWS if sys.platform == "win32" else ()), *names.split(",")]
    env = {name: os.environ[name] for name in kept if name in os.environ}
    try:
        if sys.platform == "win32":  # only for tests: it has no exec that keeps the connection
            return subprocess.run(cmd, env=env).returncode
        if os.getuid() == 0:
            import pwd

            user = pwd.getpwnam(USER)  # without this user it must not start at all
            os.setgroups([])
            os.setgid(user.pw_gid)
            os.setuid(user.pw_uid)
            if "HOME" not in names.split(","):
                env["HOME"] = user.pw_dir
        os.execvpe(cmd[0], cmd, env)
    except OSError as exc:
        print(f"Cannot start {cmd[0]}: {exc.strerror}", file=sys.stderr)
        return 127


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
