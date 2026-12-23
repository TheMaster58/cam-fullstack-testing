"""The same tests run against FakeGitHost and, with -m gitlab, against the local GitLab."""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator, Iterator
from datetime import timedelta
from pathlib import Path
from typing import Protocol

import httpx
import pytest

from app.git_host.base import GitHost
from app.git_host.fake import FakeGitHost
from app.git_host.gitlab import GitLabHost
from app.git_host.repo import ArtifactsRepo, Identity
from app.scripts import local_gitlab

BOT = Identity("Test Bot", "bot@example.test")
SECRET = "webhook-secret-11"


class Reviewer(Protocol):
    async def comment(self, iid: int, body: str) -> None: ...
    async def thread(self, iid: int, body: str, path: str, line: int, *, resolved: bool = False) -> None: ...
    async def asked(self, iid: int) -> list[str]: ...


class Remote:
    """A git host with one repository. Each test works on its own target branch."""

    def __init__(self, host: GitHost, repo: ArtifactsRepo, reviewer: Reviewer, folder: Path) -> None:
        self.host, self.repo, self.reviewer, self._folder = host, repo, reviewer, folder
        self.target = f"target-{secrets.token_hex(4)}"

    async def push(
        self, files: dict[str, str | None], *, branch: str | None = None, start: str | None = None
    ) -> tuple[str, str]:
        """Commit changes (None deletes a file) and return the branch and the commit."""
        branch = branch or f"change-{secrets.token_hex(4)}"
        path = self._folder / secrets.token_hex(4)
        async with self.repo.worktree(path, start or self.target, branch) as worktree:
            for name, content in files.items():
                file = path / name
                if content is None:
                    file.unlink()
                else:
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_text(content, "utf-8", newline="\n")
            sha = await worktree.commit(f"Change {', '.join(files)}")
            assert sha
            await worktree.push()
        await self.repo.fetch()
        return branch, sha


class FakeReviewer:
    def __init__(self, host: FakeGitHost) -> None:
        self._host = host

    async def comment(self, iid: int, body: str) -> None:
        self._host.add_comment(iid, "rita", body)

    async def thread(self, iid: int, body: str, path: str, line: int, *, resolved: bool = False) -> None:
        self._host.add_comment(iid, "rita", body, path=path, line=line, resolved=resolved)

    async def asked(self, iid: int) -> list[str]:
        return self._host.entries[iid].reviewers


class GitLabReviewer:
    """A person who comments in GitLab's own pages."""

    def __init__(self, project_url: str, token: str) -> None:
        self._http = httpx.AsyncClient(headers={"PRIVATE-TOKEN": token}, timeout=30)
        self._project = project_url

    async def comment(self, iid: int, body: str) -> None:
        response = await self._http.post(f"{self._project}/merge_requests/{iid}/notes", json={"body": body})
        response.raise_for_status()

    async def thread(self, iid: int, body: str, path: str, line: int, *, resolved: bool = False) -> None:
        mr = f"{self._project}/merge_requests/{iid}"
        refs = (await self._http.get(mr)).json()["diff_refs"]
        position = {"position_type": "text", "new_path": path, "old_path": path, "new_line": line, **refs}
        response = await self._http.post(f"{mr}/discussions", json={"body": body, "position": position})
        response.raise_for_status()
        if resolved:
            thread = f"{mr}/discussions/{response.json()['id']}"
            (await self._http.put(thread, json={"resolved": True})).raise_for_status()

    async def asked(self, iid: int) -> list[str]:
        mr = (await self._http.get(f"{self._project}/merge_requests/{iid}")).json()
        return [user["username"] for user in mr["reviewers"]]


@pytest.fixture(scope="session")
def gitlab_admin() -> Iterator[local_gitlab.Admin]:
    local_gitlab.wait_until_ready()
    with local_gitlab.admin() as admin:
        admin.delete_projects("test-", timedelta(hours=1))
        yield admin


@pytest.fixture(scope="session")
def gitlab_project(gitlab_admin: local_gitlab.Admin) -> local_gitlab.Project:
    return gitlab_admin.create_project(f"test-{secrets.token_hex(4)}")


async def fake_remote(folder: Path) -> tuple[FakeGitHost, ArtifactsRepo]:
    host = await FakeGitHost.create(folder / "remote.git", webhook_secret=SECRET)
    repo = ArtifactsRepo(folder / "mirror", host.remote, identity=BOT)
    await repo.prepare()
    return host, repo


@pytest.fixture(params=["fake", pytest.param("gitlab", marks=pytest.mark.gitlab)])
async def remote(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[Remote]:
    first = tmp_path / "first"
    first.mkdir()
    (first / "README.md").write_text("one\ntwo\nthree\n", newline="\n")
    if request.param == "fake":
        fake, repo = await fake_remote(tmp_path)
        remote = Remote(fake, repo, FakeReviewer(fake), tmp_path)
        await repo.push_first_commit(first, remote.target, "First")
        yield remote
        return
    project: local_gitlab.Project = request.getfixturevalue("gitlab_project")
    admin: local_gitlab.Admin = request.getfixturevalue("gitlab_admin")
    async with httpx.AsyncClient(timeout=30) as http:
        host = GitLabHost(http, project.url, project.path, project.token, webhook_secret=SECRET)
        repo = ArtifactsRepo(tmp_path / "mirror", host.remote, identity=BOT)
        await repo.prepare()
        reviewer = GitLabReviewer(host.api_url, admin.reviewer_token(project))
        remote = Remote(host, repo, reviewer, tmp_path)
        await repo.push_first_commit(first, remote.target, "First")
        yield remote
