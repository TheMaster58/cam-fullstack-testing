"""What happens during a run, for the live view.

Stored events survive a reload of the page. Live events, such as single words of an agent's answer, are
only passed on to whoever is watching.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import AsyncGenerator
from dataclasses import asdict, dataclass
from typing import Any
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Database
from app.models import Run, RunEvent

logger = logging.getLogger(__name__)
_EVENT_LOCK = 7281  # first key of the advisory lock; the second one is the run


@dataclass(frozen=True)
class StreamEvent:
    id: int | None  # None: live only
    type: str
    agent: str | None
    payload: dict[str, Any]
    created_at: str | None
    step_id: str | None  # of a generate run


async def append_event(
    session: AsyncSession,
    run_id: int,
    type: str,
    payload: dict[str, Any],
    *,
    step_id: UUID | None = None,
    agent: str | None = None,
) -> int:
    """Held until the transaction ends, the lock makes events of a run visible in the order of their ids.

    Otherwise a reader could go past an id whose transaction has not been committed yet.
    """
    await session.execute(select(func.pg_advisory_xact_lock(_EVENT_LOCK, run_id % 2**31)))
    event = RunEvent(run_id=run_id, step_id=step_id, type=type, agent=agent, payload=payload)
    session.add(event)
    await session.flush()
    return event.id


async def publish_live(
    redis: Redis,
    run_id: int,
    type: str,
    payload: dict[str, Any],
    *,
    step_id: UUID | None = None,
    agent: str | None = None,
) -> None:
    event = {"type": type, "agent": agent, "payload": payload, "step_id": str(step_id) if step_id else None}
    try:
        await redis.publish(f"run:{run_id}", json.dumps(event))
    except (RedisError, OSError):
        logger.debug("Redis cannot be reached")  # nobody can watch now, but the run goes on


async def stream(
    db: Database, redis: Redis, run_id: int, after: int, poll_s: float = 1
) -> AsyncGenerator[StreamEvent]:
    """Stored events after the id `after`, then new ones as they come, until the run has finished."""
    async with redis.pubsub() as channel:
        await channel.subscribe(f"run:{run_id}")
        while True:
            async with db.session() as session:  # opened per query: a viewer must not hold a connection
                # Read the status first: whatever happened before the end is then in the query below.
                status = await session.scalar(select(Run.status).where(Run.id == run_id))
                events = (
                    await session.scalars(
                        select(RunEvent)
                        .where(RunEvent.run_id == run_id, RunEvent.id > after)
                        .order_by(RunEvent.id)
                        .limit(500)
                    )
                ).all()
            for event in events:
                after = event.id
                yield StreamEvent(
                    event.id,
                    event.type,
                    event.agent,
                    event.payload,
                    event.created_at.isoformat(),
                    str(event.step_id) if event.step_id else None,
                )
            if events:
                continue
            if status is None or not status.active:
                return
            until = time.monotonic() + poll_s
            while (left := until - time.monotonic()) > 0:
                message = await channel.get_message(ignore_subscribe_messages=True, timeout=left)
                if message is not None:
                    yield StreamEvent(None, created_at=None, **json.loads(message["data"]))


def to_sse(event: StreamEvent) -> str:
    data = {key: value for key, value in asdict(event).items() if key != "id"}
    return (f"id: {event.id}\n" if event.id else "") + f"data: {json.dumps(data)}\n\n"
