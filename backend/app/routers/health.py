from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy import text

from app import poller
from app.db import Database, migrations_current

router = APIRouter(tags=["health"])
logger = logging.getLogger(__name__)
_TIMEOUT_S = 3
_WARN = timedelta(days=14)  # before the GitLab token expires


class Health(BaseModel):
    status: Literal["ok", "error"]
    database: Literal["ok", "error"]
    redis: Literal["ok", "error"]
    migrations: Literal["ok", "outdated", "error"]
    # Only for information: without GitLab, the app itself still works
    gitlab: Literal["ok", "warning", "error"]
    gitlab_problem: str | None
    gitlab_token_expires: date | None  # None: never, or not known


@router.get("/health", responses={503: {"model": Health}})
async def health(request: Request, response: Response) -> Health:
    result = await check_health(request.app.state.db, request.app.state.redis)
    if result.status != "ok":
        response.status_code = 503
    return result


async def check_health(db: Database, redis: Redis) -> Health:
    async def query() -> bool:
        async with db.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True

    async def ping() -> bool:
        return bool(await redis.ping())

    async def reported() -> tuple[str | None, date | None]:
        try:
            async with asyncio.timeout(_TIMEOUT_S):
                return await poller.last_problem(redis), await poller.token_expires(redis)
        except TimeoutError:
            return None, None

    database, cache, migrations, (problem, expires) = await asyncio.gather(
        _try("database", query()),
        _try("redis", ping()),
        _try("migrations", migrations_current(db)),
        reported(),
    )
    gitlab: Literal["ok", "warning", "error"] = "error" if problem else "ok"
    today = datetime.now(UTC).date()
    if not problem and expires and expires - today <= _WARN:
        gitlab = "warning"
        verb = "expires" if expires >= today else "expired"
        problem = f"The GitLab access token {verb} on {expires}. Replace it (see docs/GITLAB_SETUP.md, B6)."
    return Health(
        status="ok" if database and cache and migrations else "error",
        database="ok" if database else "error",
        redis="ok" if cache else "error",
        migrations={True: "ok", False: "outdated", None: "error"}[migrations],
        gitlab=gitlab,
        gitlab_problem=problem,
        gitlab_token_expires=expires,
    )


async def _try(name: str, check: Awaitable[bool]) -> bool | None:
    """None if the check itself failed. The reason goes to the log only: it may name hosts and users."""
    try:
        async with asyncio.timeout(_TIMEOUT_S):
            return await check
    except Exception as exc:
        logger.warning("Health check: %s failed: %s", name, type(exc).__name__)
        return None
