import asyncio
import json
from typing import Any

import pytest

from app.events import append_event, publish_live, stream
from app.models import Role, Run, RunStatus
from app.runs import lock_run
from tests.conftest import AddUser
from tests.jobs.conftest import AddJob


async def add(app: Any, run_id: int, *texts: str) -> list[int]:
    ids = []
    for value in texts:
        async with app.state.db.begin() as session:
            ids.append(await append_event(session, run_id, "log", {"text": value}, agent="planner"))
    return ids


async def finish(app: Any, run_id: int) -> None:
    async with app.state.db.begin() as session:
        (await session.get(Run, run_id)).status = RunStatus.passed


async def reaches(seen: list[Any], length: int) -> None:
    async with asyncio.timeout(5):
        while len(seen) < length:  # noqa: ASYNC110
            await asyncio.sleep(0.02)


async def test_stored_then_live_events_without_gaps(app: Any, add_job: AddJob) -> None:
    run_id = (await add_job()).run_id
    await add(app, run_id, "a", "b")
    seen: list[Any] = []

    async def follow() -> None:
        async for event in stream(app.state.db, app.state.redis, run_id, after=0):
            seen.append(event.payload.get("text"))

    task = asyncio.create_task(follow())
    await reaches(seen, 2)
    await publish_live(app.state.redis, run_id, "message.delta", {"text": "live"})
    await reaches(seen, 3)
    await add(app, run_id, "c")
    await finish(app, run_id)
    await asyncio.wait_for(task, 5)  # ends by itself when the run has ended
    assert seen == ["a", "b", "live", "c"]


async def test_a_slow_writer_is_not_skipped(app: Any, add_job: AddJob) -> None:
    """The first event is saved later than the second one. A reader must still see both, in order."""
    run_id = (await add_job()).run_id
    seen: list[Any] = []

    async def follow() -> None:
        async for event in stream(app.state.db, app.state.redis, run_id, after=0, poll_s=0.02):
            seen.append(event.payload["text"])

    reader = asyncio.create_task(follow())
    async with app.state.db.begin() as session:
        await append_event(session, run_id, "log", {"text": "first"})
        fast = asyncio.create_task(add(app, run_id, "second"))
        await asyncio.sleep(0.3)
    await asyncio.wait_for(fast, 3)
    await reaches(seen, 2)
    await finish(app, run_id)
    await asyncio.wait_for(reader, 5)
    assert seen == ["first", "second"]


async def test_events_can_be_added_while_the_run_is_locked(app: Any, add_job: AddJob) -> None:
    """Otherwise two transactions could each wait for the lock that the other one holds."""
    run_id = (await add_job()).run_id
    async with app.state.db.begin() as session:
        await lock_run(session, run_id)
        await asyncio.wait_for(add(app, run_id, "from the worker"), 3)
        await append_event(session, run_id, "log", {})


async def test_event_endpoint_resumes_after_the_last_event(app: Any, add_job: AddJob, user: AddUser) -> None:
    run_id = (await add_job()).run_id
    first, second = await add(app, run_id, "a", "line\nbreak")
    await finish(app, run_id)
    client = await user()
    response = await client.get(f"/api/runs/{run_id}/events", headers={"Last-Event-ID": str(first)})
    assert response.headers["Content-Type"].startswith("text/event-stream")
    blocks = [b for b in response.text.split("\n\n") if b]
    assert blocks[0].startswith(f"id: {second}\n")
    data = json.loads(blocks[0].split("data: ", 1)[1])
    assert (data["type"], data["agent"], data["payload"]) == ("log", "planner", {"text": "line\nbreak"})
    assert blocks[1:] == ["event: end\ndata: {}"]


async def test_an_open_stream_keeps_no_database_connection(app: Any, add_job: AddJob) -> None:
    run_id = (await add_job()).run_id
    events = stream(app.state.db, app.state.redis, run_id, after=0)
    task = asyncio.ensure_future(anext(events))
    await asyncio.sleep(0.3)
    assert app.state.db.engine.pool.checkedout() == 0
    await add(app, run_id, "x")
    await asyncio.wait_for(task, 5)
    await events.aclose()


async def test_events_of_an_unknown_run(user: AddUser) -> None:
    client = await user()
    assert (await client.get("/api/runs/987654321/events")).status_code == 404


@pytest.mark.parametrize(("role", "status"), [(Role.viewer, 403), (Role.qa, 202)])
async def test_cancel_needs_the_qa_role(user: AddUser, add_job: AddJob, role: Role, status: int) -> None:
    job = await add_job()
    client = await user(role)
    assert (await client.post(f"/api/runs/{job.run_id}/cancel")).status_code == status


async def test_live_events_do_not_need_redis() -> None:
    """An agent must not fail because nobody can watch it."""
    from redis.asyncio import Redis

    from app.events import publish_live

    await publish_live(Redis.from_url("redis://localhost:1/0"), 1, "message.delta", {"text": "Hi"})
