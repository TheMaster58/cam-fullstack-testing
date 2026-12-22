from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update

from app.auth.deps import CurrentUser, Db
from app.models import NOTIFYING_EVENTS, Run, RunEvent, User
from app.routers.common import In
from app.routers.runs import RunOut, load_runs

router = APIRouter(prefix="/notifications", tags=["notifications"])
_DAYS = 30
_KIND: dict[str, Literal["review", "failed"]] = {
    "run.awaiting_review": "review",
    "run.failed": "failed",
    "run.error": "failed",
}  # the others: completed


class NotificationOut(BaseModel):
    id: int
    kind: Literal["review", "failed", "completed"]
    run: RunOut
    agent: str | None  # of the step, in a generate run
    position: int | None
    created_at: datetime
    unread: bool


class NotificationsOut(BaseModel):
    unread: int
    items: list[NotificationOut]  # the newest first


class ReadIn(In):
    up_to: Annotated[int, Field(ge=0, le=2**63 - 1)]  # id of the newest one that was shown


@router.get("")
async def get_notifications(user: CurrentUser, db: Db) -> NotificationsOut:
    """What happened to the runs you have started, in the last 30 days."""
    mine = (
        select(RunEvent)
        .join(Run, Run.id == RunEvent.run_id)
        .where(
            Run.triggered_by == user.id,
            RunEvent.type.in_(NOTIFYING_EVENTS),
            RunEvent.created_at > datetime.now(UTC) - timedelta(days=_DAYS),
        )
    )
    unread = mine.where(RunEvent.id > user.notifications_seen_id).subquery()
    count = await db.scalar(select(func.count()).select_from(unread))
    events = (await db.scalars(mine.order_by(RunEvent.id.desc()).limit(20))).all()
    ids = {event.run_id for event in events}
    runs = {run.id: run for run in await load_runs(db, Run.id.in_(ids), limit=20)} if ids else {}
    items = [
        NotificationOut(
            id=event.id,
            kind=_KIND.get(event.type, "completed"),
            run=runs[event.run_id],
            agent=event.payload.get("agent"),
            position=event.payload.get("position"),
            created_at=event.created_at,
            unread=event.id > user.notifications_seen_id,
        )
        for event in events
    ]
    return NotificationsOut(unread=count or 0, items=items)


@router.post("/read", status_code=204)
async def read_notifications(body: ReadIn, user: CurrentUser, db: Db) -> None:
    seen = func.greatest(User.notifications_seen_id, body.up_to)
    await db.execute(update(User).where(User.id == user.id).values(notifications_seen_id=seen))
    await db.commit()
