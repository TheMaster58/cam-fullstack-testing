"""Asks GitLab about the merge requests in review, for when its webhooks cannot reach us."""

from __future__ import annotations

import asyncio
import logging

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select

from app.db import Database
from app.git_host.base import GitHost, GitHostError
from app.models import RunStep, StepStatus
from app.reviews import sync

logger = logging.getLogger(__name__)
_PROBLEM = "gitlab:problem"
_MAX_WAIT_S = 900


async def serve(
    db: Database, redis: Redis, host: GitHost | None, stop: asyncio.Event, interval_s: float
) -> None:
    """Until `stop` is set. While GitLab has problems, it is asked less and less often."""
    if host is None:
        return
    wait = interval_s
    while not stop.is_set():
        try:
            problem = await check(db, host)
            wait = interval_s
        except GitHostError as exc:
            problem = exc.message
            wait = min(wait * 2, max(_MAX_WAIT_S, interval_s))
            logger.warning("Checking merge requests: %s Trying again in %.0f s.", problem, wait)
        except Exception:
            logger.exception("Checking merge requests failed: trying again soon")
            problem, wait = None, interval_s
        await _report(redis, problem, wait)
        try:
            await asyncio.wait_for(stop.wait(), wait)
        except TimeoutError:
            pass


async def check(db: Database, host: GitHost) -> str | None:
    """One round. Returns a problem with single merge requests; if GitLab does not work, it raises."""
    async with db.session() as session:
        rows = await session.execute(
            select(RunStep.mr_iid, RunStep.run_id)
            .where(RunStep.status == StepStatus.in_review, RunStep.mr_iid.is_not(None))
            .distinct()
            .order_by(RunStep.mr_iid)
        )
        waiting = [(iid, run_id) for iid, run_id in rows if iid is not None]
    problem = None
    for iid, run_id in waiting:
        try:
            await sync(db, host, iid)
        except GitHostError as exc:
            if exc.status != 404:
                raise
            problem = f"GitLab no longer shows us the merge request !{iid} of run #{run_id}"
            logger.warning(problem)
    return problem


async def last_problem(redis: Redis) -> str | None:
    """For the health check of the API, which is another process."""
    try:
        found = await redis.get(_PROBLEM)
    except (RedisError, OSError):
        return None  # reported as a problem of Redis
    return str(found) if found else None


async def _report(redis: Redis, problem: str | None, wait_s: float) -> None:
    try:
        if problem:
            await redis.set(_PROBLEM, problem, ex=int(2 * wait_s) + 60)  # not forever, if this process ends
        else:
            await redis.delete(_PROBLEM)
    except (RedisError, OSError):
        logger.warning("Redis cannot be reached")
