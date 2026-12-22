"""How many runs may be active at the same time."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.errors import AppError
from app.models import Run, RunStatus, User

_LOCK = 7_281_002  # any number that nothing else in this database uses


async def check_limits(session: AsyncSession, user: User, settings: Settings) -> None:
    """Call it just before adding a run: until the commit, nobody else can start one.

    Runs in review do not count, because they keep no worker busy.
    """
    await session.execute(select(func.pg_advisory_xact_lock(_LOCK)))
    own = func.count().filter(Run.triggered_by == user.id)
    active = Run.status.in_([RunStatus.queued, RunStatus.running])
    total, mine = (await session.execute(select(func.count(), own).select_from(Run).where(active))).one()
    if mine >= (limit := settings.max_active_runs_per_user):
        message = f"You have reached the limit of active runs ({limit}). Wait until one of them has finished."
        raise AppError(429, "too_many_runs", message)
    if total >= (limit := settings.max_active_runs):
        message = f"The app has reached its limit of active runs ({limit}). Try again in a few minutes."
        raise AppError(429, "too_many_runs", message)
