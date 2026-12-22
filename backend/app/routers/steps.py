"""One agent's work in a generate run, and what reviewers can do with it."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import AfterValidator, BaseModel, Field, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession

from app import reviews
from app.auth.deps import CurrentUser, Db, Qa
from app.errors import AppError
from app.git_host.base import MR, FileDiff, GitHost, GitHostError, MRState
from app.models import ReviewedVia, RunStep, StepStatus
from app.routers.common import In, Out, find

router = APIRouter(prefix="/steps", tags=["review"])
_Words = Annotated[str, Field(max_length=20_000), AfterValidator(lambda text: text.replace("\0", ""))]
_Commit = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]


class StepOut(Out):
    id: UUID
    run_id: int
    position: int
    step_name: str
    agent_name: str
    requires_approval: bool  # False: shares the merge request of the next step
    status: StepStatus
    attempt: int
    feedback: str | None
    error: str | None
    branch: str | None
    mr_iid: int | None
    mr_url: str | None
    merge_sha: str | None
    reviewed_by: str | None
    reviewed_via: ReviewedVia | None
    started_at: datetime | None
    finished_at: datetime | None


class MergeRequestOut(Out):
    state: MRState
    sha: str  # to be sent back with a merge or an edit
    draft: bool
    has_conflicts: bool
    problem: str | None  # why it cannot be merged now


class FileDiffOut(Out):
    path: str
    old_path: str
    change: Literal["added", "modified", "deleted", "renamed"]
    text: str
    truncated: bool


class CommentOut(Out):
    author: str
    body: str
    path: str | None
    line: int | None
    created_at: datetime
    via: ReviewedVia


class StepDetailsOut(StepOut):
    output_md: str | None
    prompt_version_ids: dict[str, str] | None
    mr: MergeRequestOut | None
    diff: list[FileDiffOut]
    comments: list[CommentOut]
    git_problem: str | None  # why some of the last three are missing


@router.get("/{step_id}")
async def get_step(step_id: UUID, request: Request, user: CurrentUser, db: Db) -> StepDetailsOut:
    step = await find(db, RunStep, step_id, "Step")
    mr: MR | None = None
    diff: list[FileDiff] = []
    comments: list[reviews.Comment] = []
    problem = None
    if step.mr_iid is not None:
        try:
            host = _host(request)
            # One after the other: with asyncio.gather, a failure would leave the rest running, and with it
            # the database session of a request that is over.
            mr = await host.get_mr(step.mr_iid)
            diff = await host.mr_diff(step.mr_iid)
            comments = await reviews.comments(db, host, step)
        except GitHostError as exc:
            problem = exc.message
    return StepDetailsOut(
        **StepOut.model_validate(step).model_dump(),
        output_md=step.output_md,
        prompt_version_ids=step.prompt_version_ids,
        mr=MergeRequestOut.model_validate(mr) if mr else None,
        diff=[FileDiffOut.model_validate(entry) for entry in diff],
        comments=[CommentOut.model_validate(entry) for entry in comments],
        git_problem=problem,
    )


class CommentIn(In):
    body: Annotated[_Words, StringConstraints(pattern=r"\S")]


@router.post("/{step_id}/comment", status_code=204)
async def comment(step_id: UUID, body: CommentIn, request: Request, user: Qa) -> None:
    await reviews.comment(request.app.state.db, _host(request), step_id, user, body.body)


class MergeIn(In):
    head_sha: _Commit  # what the reviewer has seen


@router.post("/{step_id}/merge")
async def merge(step_id: UUID, body: MergeIn, request: Request, user: Qa, db: Db) -> StepOut:
    """Approves the step. The next one starts, or the run is completed."""
    await reviews.merge(request.app.state.db, _host(request), step_id, user, body.head_sha)
    return await _now(db, step_id)


class ChangesIn(In):
    feedback: _Words = ""
    include_mr_comments: bool = False


@router.post("/{step_id}/request-changes")
async def request_changes(step_id: UUID, body: ChangesIn, request: Request, user: Qa, db: Db) -> StepOut:
    """The agent works on the same merge request again."""
    await reviews.request_changes(
        request.app.state.db,
        _host(request),
        step_id,
        user,
        body.feedback,
        include_mr_comments=body.include_mr_comments,
    )
    return await _now(db, step_id)


class RerunIn(In):
    feedback: _Words | None = None  # None after a failure: the same as before
    fresh: bool = False


@router.post("/{step_id}/rerun")
async def rerun(step_id: UUID, body: RerunIn, request: Request, user: Qa, db: Db) -> StepOut:
    """After a failure, or in review. `fresh` starts again from the newest main branch."""
    await reviews.request_rerun(
        request.app.state.db, _host(request), step_id, user, feedback=body.feedback, fresh=body.fresh
    )
    return await _now(db, step_id)


@router.post("/{step_id}/reject")
async def reject(step_id: UUID, request: Request, user: Qa, db: Db) -> StepOut:
    """Closes the merge request and ends the run."""
    await reviews.reject(request.app.state.db, _host(request), step_id, user)
    return await _now(db, step_id)


@router.post("/{step_id}/rebase")
async def rebase(step_id: UUID, request: Request, user: Qa, db: Db) -> StepOut:
    await reviews.rebase(request.app.state.db, _host(request), step_id)
    return await _now(db, step_id)


class EditIn(In):
    path: Annotated[str, Field(max_length=1000)]  # from the top of the repository, as in the diff
    content: Annotated[str, Field(max_length=500_000)]
    base_sha: _Commit  # the version that was edited


class EditOut(BaseModel):
    head_sha: str


@router.post("/{step_id}/edit")
async def edit(step_id: UUID, body: EditIn, request: Request, user: Qa) -> EditOut:
    """Commits a changed or new file to the merge request."""
    state = request.app.state
    sha = await reviews.edit(
        reviews.Editor(state.db, _host(request), state.repo, state.secrets, state.tokens, state.cipher),
        state.settings.data_dir.resolve() / "api/edits",
        step_id,
        user,
        path=body.path,
        content=body.content,
        base_sha=body.base_sha,
    )
    return EditOut(head_sha=sha)


def _host(request: Request) -> GitHost:
    host: GitHost | None = request.app.state.git_host
    if host is None:
        raise GitHostError(503, "no_gitlab", "GitLab is not set up: the GITLAB_ settings are missing")
    return host


async def _now(db: AsyncSession, step_id: UUID) -> StepOut:
    step = await db.get(RunStep, step_id, populate_existing=True)
    if step is None:
        raise AppError(404, "not_found", "Step not found")
    return StepOut.model_validate(step)
