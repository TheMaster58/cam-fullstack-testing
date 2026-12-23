"""What the app needs from the place where test code is reviewed. GitLab is one implementation."""

from __future__ import annotations

import hmac
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Literal, Protocol

from app.errors import AppError


class GitHostError(AppError):
    """Something did not work with Git or GitLab. The message is for people and contains no secrets."""


def branch_moved(message: str = "The branch has changed in the meantime") -> GitHostError:
    return GitHostError(409, "branch_moved", message)


def not_mergeable(message: str) -> GitHostError:
    return GitHostError(409, "not_mergeable", message)


@dataclass(frozen=True)
class Remote:
    """Where git fetches from and pushes to. The token is not part of the address."""

    url: str
    token: str | None = field(default=None, repr=False)
    ca_bundle: str | None = None


class MRState(StrEnum):
    opened = "opened"
    merged = "merged"
    closed = "closed"


@dataclass(frozen=True)
class MR:
    """A merge request."""

    iid: int
    state: MRState
    title: str
    web_url: str
    source_branch: str
    target_branch: str
    sha: str  # the newest commit of the source branch
    draft: bool
    has_conflicts: bool
    problem: str | None  # why it cannot be merged now, in words
    merge_sha: str | None  # the commit on the target branch, once merged
    decided_by: str | None = None  # who has merged or closed it


@dataclass(frozen=True)
class FileDiff:
    path: str
    old_path: str
    change: Literal["added", "modified", "deleted", "renamed"]
    text: str  # starts with the first "@@"; empty for binary files
    truncated: bool = False


@dataclass(frozen=True)
class Note:
    """A reviewer's comment that has not been resolved."""

    author: str
    body: str
    path: str | None
    line: int | None
    created_at: datetime


@dataclass(frozen=True)
class WebhookEvent:
    iid: int
    action: str  # merge, close, reopen, update, ...


class GitHost(Protocol):
    @property
    def remote(self) -> Remote: ...

    async def open_mr(
        self, source_branch: str, target_branch: str, title: str, description: str, labels: Sequence[str]
    ) -> MR: ...

    async def get_mr(self, iid: int) -> MR: ...

    async def find_mr(self, source_branch: str) -> MR | None:
        """The open one of this branch."""
        ...

    async def mr_diff(self, iid: int) -> list[FileDiff]: ...

    async def mr_discussions(self, iid: int) -> list[Note]:
        """What reviewers wrote. Comments of the app itself and resolved threads are left out."""
        ...

    async def comment(self, iid: int, body: str) -> None: ...

    async def merge(self, iid: int, message: str, sha: str) -> MR:
        """Merges exactly the commit `sha`, and deletes the source branch.

        Raises GitHostError 409 with the code `branch_moved` if the branch has a newer commit, and
        `not_mergeable` for other reasons.
        """
        ...

    async def set_draft(self, iid: int, draft: bool) -> None:
        """Drafts cannot be merged."""
        ...

    async def ask_reviewer(self, iid: int, username: str) -> bool:
        """Makes this person the reviewer. False: there is nobody with this name."""
        ...

    async def close(self, iid: int) -> None: ...

    async def rebase(self, iid: int) -> None:
        """Puts the changes on top of the target branch. The merge request then has a new `sha`."""
        ...

    async def delete_branch(self, name: str) -> None: ...

    async def token_expires(self) -> date | None:
        """The last day of our access token. None: never."""
        ...

    def verify_webhook(self, headers: Mapping[str, str], body: bytes) -> WebhookEvent | None:
        """None if the event is not about a merge request of our project. AppError 401 if it is forged."""
        ...


def read_webhook(
    headers: Mapping[str, str], body: bytes, *, secret: str | None, project: str
) -> WebhookEvent | None:
    """GitLab's format, which FakeGitHost uses too."""
    given = next((v for k, v in headers.items() if k.lower() == "x-gitlab-token"), "")
    if not secret or not hmac.compare_digest(given.encode(), secret.encode()):
        raise AppError(401, "wrong_webhook_secret", "The webhook's secret token is wrong")
    try:
        event = json.loads(body)
        if event["object_kind"] != "merge_request":
            return None
        if event["project"]["path_with_namespace"].lower() != project.lower():
            return None
        attributes = event["object_attributes"]
        # Some updates have no action
        return WebhookEvent(iid=int(attributes["iid"]), action=str(attributes.get("action") or "update"))
    except (ValueError, KeyError, TypeError):
        raise AppError(400, "bad_webhook", "This is not a GitLab webhook") from None
