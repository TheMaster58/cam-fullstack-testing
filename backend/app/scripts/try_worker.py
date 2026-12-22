"""Start a run and follow its events, to check that a worker picks it up:

docker compose exec api python -m app.scripts.try_worker [--cancel]
"""

import argparse
import asyncio

from redis.asyncio import Redis

from app.config import get_settings
from app.db import Database
from app.events import stream
from app.jobs import enqueue
from app.models import JobKind, Run
from app.runs import request_cancel


async def main(cancel: bool) -> None:
    settings = get_settings()
    db = Database(settings.database_url.get_secret_value())
    redis = Redis.from_url(settings.redis_url.get_secret_value(), decode_responses=True)
    async with db.begin() as session:
        run = Run(kind=JobKind.execute)
        session.add(run)
        await session.flush()
        await enqueue(session, JobKind.execute, run.id)
    print(f"run #{run.id} is waiting for a worker", flush=True)
    async for event in stream(db, redis, run.id, after=0):
        print(f"  {event.type} {event.payload}", flush=True)
        if cancel:
            cancel = False
            async with db.begin() as session:
                await request_cancel(session, run.id)
            print("  (cancel requested)", flush=True)
    async with db.session() as session:
        ended = await session.get_one(Run, run.id)
    print(f"run #{run.id}: {ended.status} {ended.error or ''}")
    await redis.aclose()
    await db.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cancel", action="store_true")
    asyncio.run(main(parser.parse_args().cancel))
