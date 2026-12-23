"""Runs the git command. Nothing from the user's or the machine's git settings has an influence."""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from app.git_host.base import GitHostError, Remote, branch_moved

logger = logging.getLogger(__name__)

_CONFIG = {
    "core.hooksPath": os.devnull,
    "core.autocrlf": "false",
    "core.longpaths": "true",
    # Links in the test code become small text files, so that they cannot point to files of the worker.
    "core.symlinks": "false",
    "core.fsmonitor": "false",
    "core.quotePath": "false",
    "gc.auto": "0",  # it could run while a worktree is being created
    "safe.directory": "*",
}
# git asks this for the login. The token is only in the environment of that one git process.
_CREDENTIALS = '!f() { echo username=oauth2; echo "password=$CFT_GIT_TOKEN"; }; f'


@dataclass(frozen=True)
class Result:
    code: int
    out: bytes
    err: str

    @property
    def text(self) -> str:
        return self.out.decode("utf-8", "replace").strip()


class Git:
    def __init__(self, folder: Path, remote: Remote | None = None) -> None:
        self.folder = folder
        self._remote = remote

    async def run(
        self,
        *args: str,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        stdin: str | None = None,
        network: bool = False,
        timeout_s: float = 60,
    ) -> Result:
        """The result, whether it worked or not."""
        process = await asyncio.create_subprocess_exec(
            "git",
            *args,
            cwd=cwd or self.folder,
            env=self._environment(network) | dict(env or {}),
            stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            async with asyncio.timeout(timeout_s):
                out, err = await process.communicate(None if stdin is None else stdin.encode())
        except TimeoutError:
            raise GitHostError(502, "git_failed", f"git {args[0]} took too long") from None
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
        assert process.returncode is not None
        return Result(process.returncode, out, self._redact(err.decode("utf-8", "replace")))

    async def ok(
        self,
        *args: str,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        stdin: str | None = None,
        network: bool = False,
        timeout_s: float = 60,
    ) -> Result:
        """Raises GitHostError if it did not work."""
        result = await self.run(*args, cwd=cwd, env=env, stdin=stdin, network=network, timeout_s=timeout_s)
        if result.code == 0:
            return result
        if any(sign in result.err for sign in ("[rejected]", "stale info", "(fetch first)")):
            raise branch_moved()
        logger.error("git %s failed (%s): %s", args[0], result.code, result.err.strip())
        if network:
            message = "The Git repository cannot be reached, or it refused the request"
            if "protected branch" in result.err:
                message = "This branch is protected"
            raise GitHostError(502, "git_failed", message)
        raise GitHostError(500, "git_failed", f"git {args[0]} failed. The details are in the log.")

    def _environment(self, network: bool) -> dict[str, str]:
        config = dict(_CONFIG)
        # Windows programs do not start without some of these.
        keep = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY")
        env = {k: v for k, v in os.environ.items() if k.upper() in keep}
        if network and self._remote and self._remote.token:
            env["CFT_GIT_TOKEN"] = self._remote.token
            config["credential.helper"] = _CREDENTIALS
        if network and self._remote and self._remote.ca_bundle:
            config["http.sslCAInfo"] = self._remote.ca_bundle
            if sys.platform == "win32":
                config["http.sslBackend"] = "openssl"  # the usual one there would not trust the file
        env |= {
            "LC_ALL": "C",
            "HOME": str(self.folder),
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_COUNT": str(len(config)),
        }
        for index, (key, value) in enumerate(config.items()):
            env |= {f"GIT_CONFIG_KEY_{index}": key, f"GIT_CONFIG_VALUE_{index}": value}
        return env

    def _redact(self, text: str) -> str:
        token = self._remote.token if self._remote else None
        return text.replace(token, "***") if token else text
