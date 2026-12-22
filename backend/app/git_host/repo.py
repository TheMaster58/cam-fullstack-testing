"""The artifacts repository on this machine: reading any version, and changing it in worktrees."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import stat
from collections.abc import AsyncIterator, Callable, Collection, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.git_host.base import GitHostError, Remote
from app.git_host.git import Git

__all__ = ["ArtifactsRepo", "Change", "Identity", "Remote", "Worktree"]

_NETWORK_S = 300
_NEVER_COMMITTED = "node_modules\n.playwright-mcp\n.features-gen\ntest-results\n"


@dataclass(frozen=True)
class Change:
    path: str
    kind: str  # added, modified, deleted
    link: str | None = None  # for a symbolic link: where it points


@dataclass(frozen=True)
class Identity:
    """Who the commits are from."""

    name: str
    email: str

    @property
    def env(self) -> dict[str, str]:
        return {
            "GIT_AUTHOR_NAME": self.name,
            "GIT_AUTHOR_EMAIL": self.email,
            "GIT_COMMITTER_NAME": self.name,
            "GIT_COMMITTER_EMAIL": self.email,
        }


class ArtifactsRepo:
    """Only one process may use a `folder`: at its start it removes what an earlier one left behind."""

    def __init__(self, folder: Path, remote: Remote, *, identity: Identity) -> None:
        self.remote = remote
        self._folder = folder.resolve()
        self._identity = identity
        self._git = Git(self._folder, remote)
        self._lock = asyncio.Lock()  # for commands that change the list of branches or worktrees

    async def prepare(self) -> None:
        """Call it once, before anything else."""
        self._folder.mkdir(parents=True, exist_ok=True)
        await self._git.ok("init", "--quiet", "--bare", ".")
        settings = {
            "remote.origin.url": self.remote.url,
            "remote.origin.fetch": "+refs/heads/*:refs/remotes/origin/*",
        }
        for key, value in settings.items():
            await self._git.ok("config", "--replace-all", key, value)
        (self._folder / "info").mkdir(exist_ok=True)
        (self._folder / "info/exclude").write_text(_NEVER_COMMITTED, newline="\n")
        listed = (await self._git.ok("worktree", "list", "--porcelain", "-z")).out.decode().split("\0")
        for path in (
            Path(entry.removeprefix("worktree ")) for entry in listed if entry.startswith("worktree ")
        ):
            if path.resolve() != self._folder:
                await self._remove(path)
        await self.fetch()

    async def fetch(self) -> None:
        async with self._lock:
            await self._git.ok(
                "fetch", "--quiet", "--prune", "--no-tags", "origin", network=True, timeout_s=_NETWORK_S
            )

    async def resolve(self, ref: str) -> str:
        """The commit of a branch, or of a full or shortened commit id. Fetch first to see new ones."""
        unknown = GitHostError(422, "unknown_version", f"There is no branch or commit {ref[:100]!r}")
        if "\0" in ref:
            raise unknown
        candidates = []
        if (await self._git.run("check-ref-format", f"refs/heads/{ref}")).code == 0:
            candidates.append(f"refs/remotes/origin/{ref}")
        if re.fullmatch(r"[0-9a-f]{7,40}", ref):
            candidates.append(ref)
        for candidate in candidates:
            found = await self._git.run(
                "rev-parse", "--quiet", "--verify", "--end-of-options", f"{candidate}^{{commit}}"
            )
            if found.code == 0:
                return found.text
        raise unknown

    async def contains(self, ref: str, sha: str) -> bool:
        """Is this commit part of the branch? Also False if it has not been fetched."""
        known = await self._git.run("merge-base", "--is-ancestor", sha, await self.resolve(ref))
        return known.code == 0

    async def tree(self, ref: str, prefix: str) -> list[str]:
        """All files below a folder; "" is the whole repository."""
        sha = await self.resolve(ref)
        if "\0" in prefix:
            return []
        where = ["--", prefix] if prefix else []
        listed = await self._git.ok("ls-tree", "-r", "-z", "--name-only", "--full-tree", sha, *where)
        return [name for name in listed.out.decode("utf-8", "replace").split("\0") if name]

    async def read(self, ref: str, path: str) -> bytes:
        sha = await self.resolve(ref)
        found = None if "\0" in path else await self._git.run("cat-file", "blob", f"{sha}:{path}")
        if found is None or found.code != 0:
            raise GitHostError(404, "not_found", f"There is no file {path[:200]!r} in this version")
        return found.out

    async def message(self, ref: str) -> str:
        return (await self._git.ok("log", "-1", "--format=%B", await self.resolve(ref))).text

    async def author(self, ref: str) -> str:
        return (await self._git.ok("log", "-1", "--format=%an <%ae>", await self.resolve(ref))).text

    @asynccontextmanager
    async def worktree(self, path: Path, start: str, branch: str | None = None) -> AsyncIterator[Worktree]:
        """The files of the version `start` in the new folder `path`, which is removed at the end.

        `branch` is where `push` sends the commits.
        """
        sha = await self.resolve(start)
        try:
            async with self._lock:
                await self._git.ok("worktree", "add", "--quiet", "--detach", str(path), sha)
            git_dir = (await self._git.ok("rev-parse", "--absolute-git-dir", cwd=path)).text
            yield Worktree(path, self._git, Path(git_dir), self._identity, branch)
        finally:
            await self._remove(path)

    async def push_first_commit(self, folder: Path, branch: str, message: str) -> str:
        """Fills a new branch, which has no history, with the contents of a folder."""
        index = self._folder / f"index-{uuid4().hex}"
        env = {
            "GIT_DIR": str(self._folder),
            "GIT_WORK_TREE": os.path.abspath(folder),  # noqa: ASYNC240
            "GIT_INDEX_FILE": str(index),
        }
        try:
            await self._git.ok("add", "--all", cwd=folder, env=env)
            tree = (await self._git.ok("write-tree", cwd=folder, env=env)).text
        finally:
            index.unlink(missing_ok=True)
        commit = await self._git.ok("commit-tree", tree, "-F", "-", stdin=message, env=self._identity.env)
        target = f"{commit.text}:refs/heads/{branch}"
        await self._git.ok("push", "--quiet", "origin", target, network=True, timeout_s=_NETWORK_S)
        await self.fetch()
        return commit.text

    async def _remove(self, path: Path) -> None:
        # Not `git worktree remove`: it refuses if somebody has changed the folder's .git file.
        await asyncio.to_thread(_delete, path)
        async with self._lock:
            await self._git.ok("worktree", "prune")


class Worktree:
    def __init__(self, path: Path, git: Git, git_dir: Path, identity: Identity, branch: str | None) -> None:
        self.path = path
        self._git, self._identity, self._branch = git, identity, branch
        # Always named explicitly. Agents can write to `path`, and so to the .git file in it, which could
        # otherwise lead git to a repository with prepared hooks.
        self._env = {"GIT_DIR": str(git_dir), "GIT_WORK_TREE": str(path)}

    async def commit(self, message: str, trailers: Mapping[str, str] | None = None) -> str | None:
        """Commits all changes and returns the commit, or None if there are none."""
        await self._stage()
        unchanged = await self._git.run("diff", "--cached", "--quiet", cwd=self.path, env=self._env)
        if unchanged.code == 0:
            return None
        lines = [f"--trailer={key}: {' '.join(value.split())}" for key, value in (trailers or {}).items()]
        env = self._env | self._identity.env
        await self._git.ok("commit", "--quiet", "-F", "-", *lines, cwd=self.path, env=env, stdin=message)
        return (await self._git.ok("rev-parse", "HEAD", cwd=self.path, env=self._env)).text

    async def changes(self) -> list[Change]:
        """What is different from the last commit."""
        await self._stage()
        listed = await self._diff("--raw", "-z", "--abbrev=40")
        parts = listed.split("\0")
        kinds = {"A": "added", "D": "deleted"}
        found = []
        for about, path in zip(parts[::2], parts[1::2], strict=False):
            _, mode, _, blob, status = about.split(" ")
            link = None
            if mode == "120000":
                link = (await self._git.ok("cat-file", "blob", blob)).out.decode("utf-8", "replace")
            found.append(Change(path, kinds.get(status, "modified"), link))
        return found

    async def diff(self) -> str:
        """The changes as text, without lines around them."""
        await self._stage()
        return await self._diff("--unified=0", "--text", "--no-color", "--no-ext-diff", "--no-textconv")

    async def undo(self, paths: Collection[str]) -> None:
        """Puts these files back to how they were in the last commit."""
        if paths:
            await self._stage()
            env = self._env | {"GIT_LITERAL_PATHSPECS": "1"}
            command = ["restore", "--source=HEAD", "--staged", "--worktree", "--", *paths]
            await self._git.ok(*command, cwd=self.path, env=env)

    async def _diff(self, *options: str) -> str:
        done = await self._git.ok(
            "diff", "--cached", "--no-renames", *options, "HEAD", cwd=self.path, env=self._env
        )
        return done.out.decode("utf-8", "replace")

    async def _stage(self) -> None:
        if inner := await asyncio.to_thread(self._inner_repository):
            raise GitHostError(422, "inner_repository", f"{inner} is a Git repository of its own")
        await self._git.ok("add", "--all", cwd=self.path, env=self._env)

    async def push(self, *, expected: str | None = None) -> None:
        """Adds the commits to the branch.

        With `expected`, the branch is replaced instead, but only if that is still its newest commit.
        """
        assert self._branch, "the worktree was created without a branch"
        name = f"refs/heads/{self._branch}"
        lease = [f"--force-with-lease={name}:{expected}"] if expected else []
        await self._git.ok(
            "push",
            "--quiet",
            *lease,
            "origin",
            f"HEAD:{name}",
            cwd=self.path,
            env=self._env,
            network=True,
            timeout_s=_NETWORK_S,
        )

    def _inner_repository(self) -> str | None:
        for folder, folders, files in os.walk(self.path):
            if ".git" in folders + files and Path(folder) != self.path:
                return Path(folder).relative_to(self.path).as_posix()
            if "node_modules" in folders:
                folders.remove("node_modules")
        return None


def _delete(path: Path) -> None:
    def make_writable(function: Callable[[str], Any], name: str, error: BaseException) -> None:
        if isinstance(error, FileNotFoundError):
            return
        os.chmod(name, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
        function(name)

    if path.exists():
        shutil.rmtree(path, onexc=make_writable)
