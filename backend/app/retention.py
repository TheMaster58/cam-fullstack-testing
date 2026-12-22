"""Deletes what is only interesting for a while. The results of tests and the states of runs stay."""

from __future__ import annotations

import asyncio
import logging
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, exists, select

from app.db import Database
from app.models import Run, RunEvent, RunStatus

logger = logging.getLogger(__name__)
_EVENT_DAYS = 90
_EVERY_S = 6 * 3600
_FINISHED = Run.status.not_in([status for status in RunStatus if status.active])
_DETAILS = RunEvent.type.not_like("run.%")


async def serve(
    db: Database, artifacts: Path, stop: asyncio.Event, *, artifact_days: int, interval_s: float = _EVERY_S
) -> None:
    """Until `stop` is set. Several workers may do this at the same time."""
    while not stop.is_set():
        try:
            await clean_up(db, artifacts, artifact_days=artifact_days)
        except Exception:
            logger.exception("Deleting old reports and events failed: trying again later")
        try:
            await asyncio.wait_for(stop.wait(), interval_s)
        except TimeoutError:
            pass


async def clean_up(db: Database, artifacts: Path, *, artifact_days: int) -> None:
    await _delete_reports(db, artifacts, datetime.now(UTC) - timedelta(days=artifact_days))
    await _delete_events(db, datetime.now(UTC) - timedelta(days=_EVENT_DAYS))


async def _delete_reports(db: Database, artifacts: Path, before: datetime) -> None:
    names = await asyncio.to_thread(
        lambda: [f.name for f in artifacts.iterdir()] if artifacts.exists() else []
    )
    ids = [int(name) for name in names if name.isascii() and name.isdigit() and len(name) < 19]
    old: list[int] = []
    async with db.session() as session:
        for start in range(0, len(ids), 1000):
            query = select(Run.id).where(
                Run.id.in_(ids[start : start + 1000]), _FINISHED, Run.finished_at < before
            )
            old += await session.scalars(query)
    for run_id in old:
        await asyncio.to_thread(shutil.rmtree, artifacts / str(run_id), ignore_errors=True)
    if old:
        logger.info("Deleted the reports of %s old runs", len(old))


async def _delete_events(db: Database, before: datetime) -> None:
    has_details = exists().where(RunEvent.run_id == Run.id, _DETAILS)
    query = select(Run.id).where(_FINISHED, Run.finished_at < before, has_details).limit(100)
    while True:
        async with db.begin() as session:  # in small parts, to lock nothing for long
            ids = list(await session.scalars(query))
            if not ids:
                return
            await session.execute(delete(RunEvent).where(RunEvent.run_id.in_(ids), _DETAILS))
        logger.info("Deleted the details of %s old runs", len(ids))
