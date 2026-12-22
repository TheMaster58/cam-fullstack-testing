from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Header, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.auth.deps import CurrentUser, Db, Qa
from app.errors import AppError
from app.events import stream, to_sse
from app.models import Run, RunStatus
from app.runs import request_cancel

router = APIRouter(prefix="/runs", tags=["runs"])
_KEEP_ALIVE_S = 15


class CancelOut(BaseModel):
    status: RunStatus
    cancel_requested: bool


@router.post("/{run_id}/cancel", status_code=202)
async def cancel(run_id: int, user: Qa, db: Db) -> CancelOut:
    run = await request_cancel(db, run_id)
    await db.commit()
    return CancelOut(status=run.status, cancel_requested=run.cancel_requested_at is not None)


@router.get("/{run_id}/events", response_class=StreamingResponse)
async def events(
    run_id: int, request: Request, user: CurrentUser, db: Db, last_event_id: Annotated[int, Header()] = 0
) -> StreamingResponse:
    """Server-sent events. Browsers reconnect by themselves and then send the id of the last event."""
    if await db.get(Run, run_id) is None:
        raise AppError(404, "not_found", f"Run #{run_id} not found")
    await db.close()  # the stream may stay open for an hour
    state = request.app.state

    async def body() -> AsyncIterator[str]:
        source = stream(state.db, state.redis, run_id, last_event_id)
        pending = asyncio.ensure_future(anext(source, None))
        try:
            while True:
                done, _ = await asyncio.wait({pending}, timeout=_KEEP_ALIVE_S)
                if not done:
                    yield ": still here\n\n"  # keeps proxies from closing a quiet connection
                    continue
                event = pending.result()
                if event is None:
                    yield "event: end\ndata: {}\n\n"
                    return
                yield to_sse(event)
                pending = asyncio.ensure_future(anext(source, None))
        finally:
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
            await source.aclose()

    headers = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    return StreamingResponse(body(), media_type="text/event-stream", headers=headers)
