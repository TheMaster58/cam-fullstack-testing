"""What people decide about generate runs, where both GitLab and our own state have to change.

The run stays locked while GitLab is asked, so a webhook that reports the same decision waits and then finds
nothing left to do.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import UUID

import cam
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import orchestrator
from app.auth.crypto import TokenCipher
from app.db import Database
from app.edits import commit_edit
from app.environments import resolve_services, secret_values
from app.errors import AppError
from app.events import append_event
from app.git_host.base import MR, GitHost, GitHostError, MRState
from app.git_host.source import RepoSource
from app.models import JobKind, Product, ReviewedVia, Run, RunEvent, RunStep, StepStatus, TestSuite, User
from app.runs import lock_run, request_cancel
from app.step_files import harmless, step_folder
from app.tokens import Tokens

logger = logging.getLogger(__name__)
_COMMENT = "review.comment"  # GitLab shows us as the author, so we remember who it was


@dataclass(frozen=True)
class Comment:
    author: str
    body: str
    path: str | None
    line: int | None
    created_at: datetime
    via: ReviewedVia


@dataclass(frozen=True)
class _Review:
    session: AsyncSession
    step: RunStep
    mr: MR | None  # an open one


async def merge(db: Database, host: GitHost, step_id: UUID, user: User, head_sha: str) -> None:
    """Only the commit that the reviewer has seen."""
    async with _reviewing(db, host, step_id) as review:
        assert review.mr
        message = await _merge_message(review, user)
        try:
            merged = await host.merge(review.mr.iid, message, head_sha)
        except GitHostError as exc:
            if exc.code == "branch_moved":
                raise AppError(409, exc.code, "The merge request changed. Review it again.") from None
            raise
        await orchestrator.on_mr_state(review.session, merged, via=ReviewedVia.app, reviewer=user.login)


async def reject(db: Database, host: GitHost, step_id: UUID, user: User) -> None:
    async with _reviewing(db, host, step_id) as review:
        assert review.mr
        await host.close(review.mr.iid)
        closed = await host.get_mr(review.mr.iid)
        await orchestrator.on_mr_state(review.session, closed, via=ReviewedVia.app, reviewer=user.login)


async def rebase(db: Database, host: GitHost, step_id: UUID) -> None:
    async with _reviewing(db, host, step_id) as review:
        assert review.mr
        await host.rebase(review.mr.iid)


@dataclass(frozen=True)
class Editor:
    """What an edit needs."""

    db: Database
    host: GitHost
    repo: RepoSource
    secrets: cam.SecretBackend
    tokens: Tokens
    cipher: TokenCipher


async def edit(
    editor: Editor, folder: Path, step_id: UUID, user: User, *, path: str, content: str, base_sha: str
) -> str:
    """The same rules as for agents. `folder` is for temporary files. Returns the new commit."""
    async with _reviewing(editor.db, editor.host, step_id) as review:
        session, step = review.session, review.step
        run = await session.get_one(Run, step.run_id)
        suite = await session.get_one(TestSuite, run.suite_id)
        product = await session.get_one(Product, suite.product_id)
        assert step.branch and run.runs_path and run.environment_id
        known = await secret_values(session, editor.secrets, product.id, run.environment_id)
        known += await editor.tokens.known_for(
            await resolve_services(session, product.id, run.environment_id)
        )
        if user.token_ciphertext and (token := editor.cipher.decrypt(user.token_ciphertext)):
            known.append(token)
        return await commit_edit(
            await editor.repo.newest(),
            folder,
            step.branch,
            path=path,
            content=content,
            base_sha=base_sha,
            product=product.slug,
            step_dirs=[step_folder(run.runs_path, s) for s in await orchestrator.current_steps(session, run)],
            known_secrets=known,
            user=user,
        )


async def comment(db: Database, host: GitHost, step_id: UUID, user: User, body: str) -> None:
    async with db.begin() as session:
        step = await _find(session, step_id)
        if step.mr_iid is None:
            raise AppError(409, "no_merge_request", "This step has no merge request yet")
        await _post(session, host, step, step.mr_iid, user, body)


async def request_changes(
    db: Database, host: GitHost, step_id: UUID, user: User, feedback: str, *, include_mr_comments: bool
) -> None:
    async with _reviewing(db, host, step_id) as review:
        assert review.mr
        parts = [feedback] if feedback.strip() else []
        if include_mr_comments and (found := await comments(review.session, host, review.step, new=True)):
            parts.append("Comments on the merge request:\n\n" + "\n\n".join(map(_quoted, found)))
        if not parts:
            message = "Say what should change, or leave comments on the merge request first"
            raise AppError(422, "no_feedback", message)
        await orchestrator.rerun(review.session, step_id, user, feedback="\n\n".join(parts))
        if feedback.strip():
            await _post(review.session, host, review.step, review.mr.iid, user, feedback)
        await host.set_draft(review.mr.iid, True)


async def request_rerun(
    db: Database, host: GitHost, step_id: UUID, user: User, *, feedback: str | None, fresh: bool = False
) -> None:
    """Until the agent has pushed again, the merge request is a draft, which nobody can merge."""
    async with _reviewing(db, host, step_id, or_failed=True) as review:
        await orchestrator.rerun(review.session, step_id, user, feedback=feedback, fresh=fresh)
        if review.mr:
            await host.set_draft(review.mr.iid, True)


async def sync(db: Database, host: GitHost, iid: int) -> bool:
    """Asks GitLab about a merge request. True: somebody has decided about it there, and the run went on."""
    mr = await host.get_mr(iid)
    async with db.begin() as session:
        return await orchestrator.on_mr_state(session, mr, via=ReviewedVia.gitlab, reviewer=mr.decided_by)


async def comments(
    session: AsyncSession, host: GitHost, step: RunStep, *, new: bool = False
) -> list[Comment]:
    """From GitLab and from the app. `new`: without those of the app that an earlier attempt knew."""
    if step.mr_iid is None:
        return []
    notes = [
        Comment(note.author, note.body, note.path, note.line, note.created_at, ReviewedVia.gitlab)
        for note in await host.mr_discussions(step.mr_iid)
    ]
    query = (
        select(RunEvent)
        .join(RunStep, RunStep.id == RunEvent.step_id)
        .where(RunEvent.run_id == step.run_id, RunEvent.type == _COMMENT, RunStep.branch == step.branch)
    )
    if new and step.started_at:
        query = query.where(RunEvent.created_at > step.started_at)
    own = [
        Comment(event.payload["author"], event.payload["body"], None, None, event.created_at, ReviewedVia.app)
        for event in await session.scalars(query)
    ]
    return sorted(notes + own, key=lambda found: found.created_at)


async def cancel(db: Database, host: GitHost | None, run_id: int, user: User) -> Run:
    async with db.begin() as session:
        run = await lock_run(session, run_id)
        if run.kind == JobKind.execute:
            return await request_cancel(session, run_id)
        await orchestrator.cancel(session, run_id, user)
        iids = [s.mr_iid for s in await orchestrator.current_steps(session, run) if s.mr_iid]
    if host and iids:
        await close_mr(host, iids[0])
    return run


async def close_mr(host: GitHost, iid: int) -> None:
    """The run has already ended, so a problem with GitLab is only logged."""
    try:
        await host.close(iid)
    except GitHostError as exc:
        logger.warning("The merge request !%s of a cancelled run stays open: %s", iid, exc)


@asynccontextmanager
async def _reviewing(
    db: Database, host: GitHost, step_id: UUID, *, or_failed: bool = False
) -> AsyncIterator[_Review]:
    """The locked step, if nobody has decided yet. Commits at the end."""
    async with db.begin() as session:
        step = await _find(session, step_id)
        await lock_run(session, step.run_id)
        await session.refresh(step)
        if step.status != StepStatus.in_review and not (or_failed and step.status == StepStatus.failed):
            status = step.status.replace("_", " ")
            message = f"This is not possible now: the step {step.agent_name} is {status}, not in review"
            raise AppError(409, "invalid_state", message)
        mr = await host.get_mr(step.mr_iid) if step.mr_iid else None
        if mr and mr.state != MRState.opened:
            if step.status == StepStatus.in_review:  # and we have not heard about it yet
                await orchestrator.on_mr_state(session, mr, via=ReviewedVia.gitlab, reviewer=mr.decided_by)
                decided = mr.state
            else:
                yield _Review(session, step, None)
                return
        else:
            yield _Review(session, step, mr)
            return
    raise AppError(409, "already_decided", f"Somebody has already {decided} the merge request in GitLab")


async def _find(session: AsyncSession, step_id: UUID) -> RunStep:
    step = await session.get(RunStep, step_id)
    if step is None:
        raise AppError(404, "not_found", "Step not found")
    return step


async def _post(session: AsyncSession, host: GitHost, step: RunStep, iid: int, user: User, body: str) -> None:
    payload = {"author": user.login, "body": body}
    await append_event(session, step.run_id, _COMMENT, payload, step_id=step.id)
    await host.comment(iid, f"**{user.login}** in CAM Fullstack Testing:\n\n{harmless(body)}")


async def _merge_message(review: _Review, user: User) -> str:
    step = review.step
    count = await review.session.scalar(
        select(func.count()).select_from(RunStep).where(RunStep.run_id == step.run_id)
    )
    suite = await review.session.scalar(
        select(TestSuite.name).join(Run, Run.suite_id == TestSuite.id).where(Run.id == step.run_id)
    )
    title = f"Run #{step.run_id}, step {step.position}/{count} {step.agent_name}: {suite or 'deleted suite'}"
    # The review is recorded in Git too, in case the app is gone one day
    return f"{' '.join(title.split())}\n\nReviewed-by: {user.login} (via CAM Fullstack Testing)"


def _quoted(found: Comment) -> str:
    place = "".join([f", {found.path}" if found.path else "", f", line {found.line}" if found.line else ""])
    lines: Sequence[str] = found.body.splitlines() or [""]
    return f"{found.author}{place}:\n" + "\n".join(f"> {line}" for line in lines)
