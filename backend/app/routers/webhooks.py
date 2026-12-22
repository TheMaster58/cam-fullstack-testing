"""Messages from GitLab. They have a secret instead of a session."""

from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, Request
from sqlalchemy import select

from app.db import Database
from app.errors import AppError
from app.git_host.base import GitHost, GitHostError
from app.models import RunStep, StepStatus
from app.reviews import sync

router = APIRouter(prefix="/api/webhooks", include_in_schema=False)
logger = logging.getLogger(__name__)


@router.post("/gitlab", status_code=204)
async def gitlab(request: Request, later: BackgroundTasks) -> None:
    """Only says which merge request to look at. What happened to it is always read from GitLab."""
    host: GitHost | None = request.app.state.git_host
    if host is None:
        raise AppError(503, "no_gitlab", "GitLab is not set up")
    event = host.verify_webhook(request.headers, await request.body())
    if event and event.action in ("merge", "close"):
        # GitLab waits 10 seconds for an answer, and turns off webhooks that fail repeatedly.
        later.add_task(_look, request.app.state.db, host, event.iid)


async def _look(db: Database, host: GitHost, iid: int) -> None:
    try:
        async with db.session() as session:
            query = select(RunStep.id).where(RunStep.mr_iid == iid, RunStep.status == StepStatus.in_review)
            if await session.scalar(query.limit(1)) is None:
                return
        await sync(db, host, iid)
    except GitHostError as exc:
        logger.warning("Webhook for the merge request !%s: %s The poller will look again.", iid, exc.message)
    except Exception:
        logger.exception("Webhook for the merge request !%s failed. The poller will look again.", iid)
