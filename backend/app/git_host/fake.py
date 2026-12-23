"""A GitHost without a server, for tests: merge requests in memory, commits in a local repository."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from pathlib import Path

from app.git_host.base import (
    MR,
    FileDiff,
    GitHostError,
    MRState,
    Note,
    Remote,
    WebhookEvent,
    branch_moved,
    not_mergeable,
    read_webhook,
)
from app.git_host.git import Git

_PROJECT = "qa/fake"
_WHO = {
    f"GIT_{role}_{what}": value
    for role in ("AUTHOR", "COMMITTER")
    for what, value in (("NAME", "Fake"), ("EMAIL", "fake@example.test"))
}


@dataclass
class _Entry:
    mr: MR
    description: str
    labels: list[str]
    notes: list[Note] = field(default_factory=list)
    own_comments: list[str] = field(default_factory=list)
    reviewers: list[str] = field(default_factory=list)


class FakeGitHost:
    def __init__(self, folder: Path, webhook_secret: str) -> None:
        self.remote = Remote(str(folder))
        self.entries: dict[int, _Entry] = {}
        self.expires: date | None = None
        self.people = {"rita.reviewer"}
        self._secret = webhook_secret
        self._git = Git(folder)

    @classmethod
    async def create(cls, folder: Path, *, webhook_secret: str) -> FakeGitHost:
        folder.mkdir(parents=True)  # noqa: ASYNC240
        host = cls(folder, webhook_secret)
        await host._git.ok("init", "--quiet", "--bare", ".")
        return host

    async def token_expires(self) -> date | None:
        return self.expires

    async def open_mr(
        self, source_branch: str, target_branch: str, title: str, description: str, labels: Sequence[str]
    ) -> MR:
        for entry in self.entries.values():
            if entry.mr.source_branch == source_branch and entry.mr.state == MRState.opened:
                raise GitHostError(409, "conflict", "There is already an open merge request for this branch")
        iid = len(self.entries) + 1
        mr = MR(
            iid=iid,
            state=MRState.opened,
            title=title,
            web_url=f"https://git.example/{_PROJECT}/-/merge_requests/{iid}",
            source_branch=source_branch,
            target_branch=target_branch,
            sha=await self._head(source_branch),
            draft=False,
            has_conflicts=False,
            problem=None,
            merge_sha=None,
        )
        self.entries[iid] = _Entry(mr, description, list(labels))
        return await self.get_mr(iid)

    async def get_mr(self, iid: int) -> MR:
        entry = self._entry(iid)
        if entry.mr.state == MRState.opened:
            sha = await self._head(entry.mr.source_branch)
            conflicts = await self._merged_tree(entry.mr.target_branch, sha) is None
            problem = "It is a draft" if entry.mr.draft else None
            problem = "There are conflicts with the target branch" if conflicts else problem
            entry.mr = replace(entry.mr, sha=sha, has_conflicts=conflicts, problem=problem)
        return entry.mr

    async def find_mr(self, source_branch: str) -> MR | None:
        for iid, entry in self.entries.items():
            if entry.mr.source_branch == source_branch and entry.mr.state == MRState.opened:
                return await self.get_mr(iid)
        return None

    async def mr_diff(self, iid: int) -> list[FileDiff]:
        mr = await self.get_mr(iid)
        target = f"{mr.merge_sha}^1" if mr.merge_sha else mr.target_branch  # as it was before the merge
        spec = f"{target}...{mr.sha}"
        names = (await self._git.ok("diff", "--name-status", "--no-renames", "-z", spec)).out.decode()
        parts = names.split("\0")
        changes = {"A": "added", "M": "modified", "D": "deleted"}
        found = []
        for status, path in zip(parts[::2], parts[1::2], strict=False):
            shown = (await self._git.ok("diff", spec, "--", f":(literal){path}")).out.decode()
            text = shown[shown.index("@@") :] if "@@" in shown else ""
            found.append(FileDiff(path, path, changes[status], text))  # type: ignore[arg-type]
        return found

    async def mr_discussions(self, iid: int) -> list[Note]:
        return list(self._entry(iid).notes)

    async def comment(self, iid: int, body: str) -> None:
        self._entry(iid).own_comments.append(body)

    async def merge(self, iid: int, message: str, sha: str) -> MR:
        mr = await self.get_mr(iid)
        if mr.state != MRState.opened:
            raise not_mergeable(f"The merge request is already {mr.state}")
        if mr.sha != sha:
            raise branch_moved()
        if mr.problem:
            raise not_mergeable(mr.problem)
        tree = await self._merged_tree(mr.target_branch, sha)
        assert tree
        target = await self._head(mr.target_branch)
        parents = ["-p", target, "-p", sha]
        done = await self._git.ok("commit-tree", tree, *parents, "-F", "-", stdin=message, env=_WHO)
        await self._git.ok("update-ref", f"refs/heads/{mr.target_branch}", done.text, target)
        await self.delete_branch(mr.source_branch)
        merged = replace(mr, state=MRState.merged, merge_sha=done.text, decided_by="fake")
        self._entry(iid).mr = merged
        return merged

    async def set_draft(self, iid: int, draft: bool) -> None:
        entry = self._entry(iid)
        entry.mr = replace(entry.mr, draft=draft)

    async def ask_reviewer(self, iid: int, username: str) -> bool:
        if username not in self.people:
            return False
        self._entry(iid).reviewers = [username]
        return True

    async def close(self, iid: int) -> None:
        entry = self._entry(iid)
        if entry.mr.state == MRState.merged:
            raise GitHostError(409, "conflict", "The merge request is already merged")
        entry.mr = replace(entry.mr, state=MRState.closed, decided_by="fake")

    async def rebase(self, iid: int) -> None:
        mr = await self.get_mr(iid)
        target = await self._head(mr.target_branch)
        listed = await self._git.ok("rev-list", "--reverse", f"{target}..{mr.sha}")
        head = target
        for commit in listed.text.split():
            merged = await self._git.run(
                "merge-tree", "--write-tree", f"--merge-base={commit}^", head, commit
            )
            if merged.code != 0:
                raise not_mergeable("There are conflicts with the target branch")
            text = (await self._git.ok("log", "-1", "--format=%B", commit)).text
            tree = merged.text.splitlines()[0]
            made = await self._git.ok("commit-tree", tree, "-p", head, "-F", "-", stdin=text, env=_WHO)
            head = made.text
        await self._git.ok("update-ref", f"refs/heads/{mr.source_branch}", head)

    async def delete_branch(self, name: str) -> None:
        await self._git.ok("update-ref", "-d", f"refs/heads/{name}")

    def verify_webhook(self, headers: Mapping[str, str], body: bytes) -> WebhookEvent | None:
        return read_webhook(headers, body, secret=self._secret, project=_PROJECT)

    # Only for tests

    def add_comment(
        self,
        iid: int,
        author: str,
        body: str,
        *,
        path: str | None = None,
        line: int | None = None,
        resolved: bool = False,
    ) -> None:
        """As a reviewer."""
        if not resolved:
            self._entry(iid).notes.append(Note(author, body, path, line, datetime.now(UTC)))

    def webhook(self, iid: int, action: str) -> tuple[dict[str, str], bytes]:
        """What GitLab would send."""
        event = {
            "object_kind": "merge_request",
            "project": {"path_with_namespace": _PROJECT},
            "object_attributes": {"iid": iid, "action": action},
        }
        return {"X-Gitlab-Token": self._secret}, json.dumps(event).encode()

    def _entry(self, iid: int) -> _Entry:
        if iid not in self.entries:
            raise GitHostError(404, "not_found", f"There is no merge request !{iid}")
        return self.entries[iid]

    async def _head(self, branch: str) -> str:
        found = await self._git.run("rev-parse", "--quiet", "--verify", f"refs/heads/{branch}")
        if found.code != 0:
            raise GitHostError(404, "not_found", f"There is no branch {branch}")
        return found.text

    async def _merged_tree(self, target: str, sha: str) -> str | None:
        """None: there are conflicts."""
        merged = await self._git.run("merge-tree", "--write-tree", f"refs/heads/{target}", sha)
        return merged.text.splitlines()[0] if merged.code == 0 else None
