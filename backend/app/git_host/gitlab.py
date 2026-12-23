"""GitHost for GitLab, through its REST API."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime
from typing import Any
from urllib.parse import quote

import httpx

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

logger = logging.getLogger(__name__)

_DRAFT = "Draft: "
_INVALID = "gitlab_invalid"
_NO_ONE, _MAINTAINERS = 0, 40
# GitLab works these out in the background.
_UNDECIDED = {"unchecked", "checking", "preparing", "approvals_syncing"}
_NOT_APPROVED = "Approvals are missing in GitLab"
_PROBLEMS = {
    "conflict": "There are conflicts with the target branch",
    "draft_status": "It is a draft",
    "not_approved": _NOT_APPROVED,
    "requested_changes": "A reviewer asked for changes in GitLab",
    "discussions_not_resolved": "There are open threads in GitLab",
    "ci_must_pass": "A pipeline in GitLab has to pass first",
    "ci_still_running": "A pipeline in GitLab is still running",
    "need_rebase": "It has to be rebased first",
}


class GitLabHost:
    def __init__(
        self,
        http: httpx.AsyncClient,
        url: str,
        project: str,
        token: str,
        *,
        webhook_secret: str | None = None,
        ca_bundle: str | None = None,
    ) -> None:
        self.api_url = f"{url}/api/v4/projects/{quote(project, safe='')}"
        self.remote = Remote(f"{url}/{project}.git", token, ca_bundle)
        self._http, self._user_url, self._project = http, f"{url}/api/v4/user", project
        self._token, self._webhook_secret = token, webhook_secret
        self._own_id: int | None = None

    # Merge requests

    async def open_mr(
        self, source_branch: str, target_branch: str, title: str, description: str, labels: Sequence[str]
    ) -> MR:
        body = {
            "source_branch": source_branch,
            "target_branch": target_branch,
            "title": title,
            "description": description,
            "labels": ",".join(labels),
            "remove_source_branch": True,
        }
        if await self._head(source_branch) is None:
            raise GitHostError(404, "not_found", f"There is no branch {source_branch}")
        until = time.monotonic() + 15
        while True:
            try:
                opened = await self._call("POST", "/merge_requests", body)
                return await self.get_mr(opened["iid"])
            except GitHostError as exc:
                # Right after a push, this part of GitLab may not know the branch yet.
                if exc.code != _INVALID or time.monotonic() > until:
                    raise
            await asyncio.sleep(0.5)

    async def get_mr(self, iid: int) -> MR:
        """Waits up to 15 seconds for GitLab to find out about new commits and conflicts."""
        until = time.monotonic() + 15
        while True:
            data = await self._call("GET", f"/merge_requests/{iid}")
            settled = data["state"] != "opened" or (
                data["detailed_merge_status"] not in _UNDECIDED
                and data["sha"] == await self._head(data["source_branch"])
            )
            if settled or time.monotonic() > until:
                mr = _to_mr(data)
                if data["detailed_merge_status"] == "not_approved" and mr.problem == _NOT_APPROVED:
                    return replace(mr, problem=await self._approvals(iid))
                return mr
            await asyncio.sleep(0.5)

    async def _approvals(self, iid: int) -> str:
        """How many are missing. Only paid versions of GitLab know."""
        try:
            left = (await self._call("GET", f"/merge_requests/{iid}/approvals")).get("approvals_left")
        except GitHostError:
            left = None
        return f"Waiting for {left} approval{'s' if left > 1 else ''} in GitLab" if left else _NOT_APPROVED

    async def find_mr(self, source_branch: str) -> MR | None:
        query = f"state=opened&source_branch={quote(source_branch, safe='')}"
        found = await self._call("GET", f"/merge_requests?{query}")
        return await self.get_mr(found[0]["iid"]) if found else None

    async def mr_diff(self, iid: int) -> list[FileDiff]:
        return [_to_diff(entry) for entry in await self._list(f"/merge_requests/{iid}/diffs")]

    async def mr_discussions(self, iid: int) -> list[Note]:
        if self._own_id is None:
            self._own_id = (await self._call("GET", self._user_url))["id"]
        notes = []
        for discussion in await self._list(f"/merge_requests/{iid}/discussions"):
            thread = [note for note in discussion["notes"] if not note["system"]]
            resolvable = [note for note in thread if note.get("resolvable")]
            if resolvable and all(note["resolved"] for note in resolvable):
                continue
            for note in thread:
                if note["author"]["id"] == self._own_id:
                    continue
                position = note.get("position") or {}
                notes.append(
                    Note(
                        author=note["author"]["username"],
                        body=note["body"],
                        path=position.get("new_path"),
                        line=position.get("new_line") or position.get("old_line"),
                        created_at=datetime.fromisoformat(note["created_at"]),
                    )
                )
        return notes

    async def comment(self, iid: int, body: str) -> None:
        await self._call("POST", f"/merge_requests/{iid}/notes", {"body": body})

    async def merge(self, iid: int, message: str, sha: str) -> MR:
        mr = await self.get_mr(iid)
        if mr.state != MRState.opened:
            raise not_mergeable(f"The merge request is already {mr.state}")
        if mr.sha != sha:
            raise branch_moved()
        if mr.problem:
            raise not_mergeable(mr.problem)
        body = {"sha": sha, "merge_commit_message": message, "squash": False}
        try:
            data = await self._call("PUT", f"/merge_requests/{iid}/merge", body)
        except GitHostError as exc:
            if exc.status == 409:  # GitLab compares the sha again
                raise branch_moved() from None
            raise
        await self.delete_branch(mr.source_branch)
        return _to_mr(data)

    async def set_draft(self, iid: int, draft: bool) -> None:
        data = await self._call("GET", f"/merge_requests/{iid}")
        if data["draft"] != draft:
            title = _DRAFT + data["title"] if draft else _to_mr(data).title
            await self._call("PUT", f"/merge_requests/{iid}", {"title": title})

    async def ask_reviewer(self, iid: int, username: str) -> bool:
        found = await self._call("GET", f"{self._user_url}s?username={quote(username, safe='')}")
        if not found:
            return False
        await self._call("PUT", f"/merge_requests/{iid}", {"reviewer_ids": [found[0]["id"]]})
        return True

    async def close(self, iid: int) -> None:
        data = await self._call("GET", f"/merge_requests/{iid}")
        if data["state"] == "merged":
            raise GitHostError(409, "conflict", "The merge request is already merged")
        if data["state"] != "closed":
            await self._call("PUT", f"/merge_requests/{iid}", {"state_event": "close"})

    async def rebase(self, iid: int) -> None:
        if (await self.get_mr(iid)).has_conflicts:
            raise not_mergeable(_PROBLEMS["conflict"])
        await self._call("PUT", f"/merge_requests/{iid}/rebase")
        until = time.monotonic() + 60
        while time.monotonic() < until:
            data = await self._call("GET", f"/merge_requests/{iid}?include_rebase_in_progress=true")
            if not data["rebase_in_progress"]:
                if data.get("merge_error"):
                    raise not_mergeable("GitLab could not rebase the changes")
                return
            await asyncio.sleep(0.5)
        raise GitHostError(502, "gitlab_failed", "GitLab did not finish the rebase within a minute")

    async def delete_branch(self, name: str) -> None:
        until = time.monotonic() + 15
        while True:
            try:
                await self._call("DELETE", f"/repository/branches/{quote(name, safe='')}")
                return
            except GitHostError as exc:
                if exc.status == 404:
                    return
                # After a merge, GitLab may be deleting it at this very moment.
                if exc.code != _INVALID or time.monotonic() > until:
                    raise
            await asyncio.sleep(0.5)

    async def token_expires(self) -> date | None:
        host = self.api_url.split("/projects/")[0]
        found = (await self._call("GET", f"{host}/personal_access_tokens/self")).get("expires_at")
        return date.fromisoformat(found) if found else None

    def verify_webhook(self, headers: Mapping[str, str], body: bytes) -> WebhookEvent | None:
        return read_webhook(headers, body, secret=self._webhook_secret, project=self._project)

    # Setting up the project. All of these can be repeated; True means that something was changed.

    async def ensure_settings(self) -> bool:
        wanted = {
            "merge_method": "merge",
            "squash_option": "never",
            "remove_source_branch_after_merge": True,
            "only_allow_merge_if_all_discussions_are_resolved": False,
        }
        current = await self._call("GET", self.api_url)
        if all(current.get(name) == value for name, value in wanted.items()):
            return False
        await self._call("PUT", self.api_url, wanted)
        return True

    async def ensure_protected(self, branch: str) -> bool:
        """Only merge requests can change the branch."""
        path = f"/protected_branches/{quote(branch, safe='')}"
        try:
            rule = await self._call("GET", path)
        except GitHostError as exc:
            if exc.status != 404:
                raise
        else:
            pushers = [level["access_level"] for level in rule["push_access_levels"]]
            mergers = [level["access_level"] for level in rule["merge_access_levels"]]
            if pushers == [_NO_ONE] and mergers == [_MAINTAINERS] and not rule["allow_force_push"]:
                return False
            await self._call("DELETE", path)
        rule = {"name": branch, "push_access_level": _NO_ONE, "merge_access_level": _MAINTAINERS}
        await self._call("POST", "/protected_branches", rule)
        return True

    async def ensure_webhook(self, url: str) -> bool:
        body = {
            "url": url,
            "token": self._webhook_secret,
            "merge_requests_events": True,
            "push_events": False,
            "enable_ssl_verification": True,
        }
        for hook in await self._list("/hooks"):
            if hook["url"] == url:
                # Always sent, because GitLab does not say whether the secret is still the same.
                await self._call("PUT", f"/hooks/{hook['id']}", body)
                return False
        await self._call("POST", "/hooks", body)
        return True

    # Requests

    async def _head(self, branch: str) -> str | None:
        try:
            found = await self._call("GET", f"/repository/branches/{quote(branch, safe='')}")
        except GitHostError as exc:
            if exc.status == 404:
                return None
            raise
        return str(found["commit"]["id"])

    async def _list(self, path: str) -> list[Any]:
        found: list[Any] = []
        page = "1"
        while page:
            response = await self._send("GET", f"{path}?per_page=100&page={page}")
            found += _json(response)
            page = response.headers.get("x-next-page", "")
        return found

    async def _call(self, method: str, path: str, body: Any = None) -> Any:
        response = await self._send(method, path, body)
        return None if response.status_code == 204 else _json(response)

    async def _send(self, method: str, path: str, body: Any = None) -> httpx.Response:
        url = path if path.startswith("http") else self.api_url + path
        try:
            response = await self._http.request(
                method, url, json=body, headers={"PRIVATE-TOKEN": self._token}
            )
        except httpx.HTTPError as exc:
            logger.error("GitLab: %s %s: %s", method, url, type(exc).__name__)
            raise _failed("GitLab cannot be reached") from None
        status = response.status_code
        if response.is_success:
            return response
        logger.error("GitLab: %s %s: %s %s", method, url, status, self._redact(response.text[:500]))
        match status:
            case 400:
                raise GitHostError(502, _INVALID, "GitLab did not accept the request")
            case 401:
                raise _failed("GitLab refused our access token. It may have expired.")
            case 403:
                raise _failed("Our access token may not do this in GitLab. It needs the role Maintainer.")
            case 404:
                raise GitHostError(404, "not_found", "GitLab does not have this")
            case 405 | 422:
                raise not_mergeable("GitLab says that it cannot be merged now")
            case 409:
                raise GitHostError(409, "conflict", "GitLab refused this, because it already exists")
        raise _failed(f"GitLab did not answer as expected ({status})")

    def _redact(self, text: str) -> str:
        return text.replace(self._token, "***")


def _failed(message: str) -> GitHostError:
    return GitHostError(502, "gitlab_failed", message)


def _json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        raise _failed("GitLab did not answer as expected") from None


def _to_mr(data: dict[str, Any]) -> MR:
    status = data.get("detailed_merge_status", "")
    problem = None
    if data["state"] == "opened" and status != "mergeable":
        problem = _PROBLEMS.get(status, f"GitLab does not allow it yet ({status.replace('_', ' ')})")
    if data["has_conflicts"]:
        problem = _PROBLEMS["conflict"]
    who = {"merged": data.get("merge_user") or data.get("merged_by"), "closed": data.get("closed_by")}
    return MR(
        iid=data["iid"],
        state=MRState(data["state"]) if data["state"] != "locked" else MRState.opened,
        title=data["title"].removeprefix(_DRAFT),
        web_url=data["web_url"],
        source_branch=data["source_branch"],
        target_branch=data["target_branch"],
        sha=data["sha"],
        draft=data["draft"],
        has_conflicts=data["has_conflicts"],
        problem=problem,
        # merge_commit_sha is missing in projects that only fast-forward
        merge_sha=(data.get("merge_commit_sha") or data["sha"]) if data["state"] == "merged" else None,
        decided_by=(who.get(data["state"]) or {}).get("username"),
    )


def _to_diff(entry: dict[str, Any]) -> FileDiff:
    change = (
        "added"
        if entry["new_file"]
        else "deleted"
        if entry["deleted_file"]
        else "renamed"
        if entry["renamed_file"]
        else "modified"
    )
    truncated = bool(entry.get("too_large") or entry.get("collapsed"))
    return FileDiff(entry["new_path"], entry["old_path"], change, entry["diff"], truncated)  # type: ignore[arg-type]
