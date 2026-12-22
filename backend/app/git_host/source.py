"""The artifacts repository, fetched when somebody needs it for the first time."""

from __future__ import annotations

import asyncio
from pathlib import Path

from app.git_host.base import GitHost, GitHostError
from app.git_host.repo import ArtifactsRepo, Identity


class RepoSource:
    """One per process, with a `folder` of its own. `host` is None if GitLab is not set up."""

    def __init__(self, folder: Path, host: GitHost | None, identity: Identity | None) -> None:
        self._folder, self._host, self._identity = folder, host, identity
        self._repo: ArtifactsRepo | None = None
        self._lock = asyncio.Lock()

    async def newest(self) -> ArtifactsRepo:
        """The repository with everything that has been pushed until now."""
        if self._host is None or self._identity is None:
            raise GitHostError(503, "no_gitlab", "GitLab is not set up: the GITLAB_ settings are missing")
        async with self._lock:
            if self._repo is None:
                repo = ArtifactsRepo(self._folder, self._host.remote, identity=self._identity)
                await repo.prepare()  # if this fails, the next request tries again
                self._repo = repo
                return repo
        await self._repo.fetch()
        return self._repo
