"""Asks MCP servers for their tools.

The agents' worker does it, because only there are local servers installed and kept away from our
secrets. The API leaves a request in Redis and waits for the answer.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any
from uuid import UUID, uuid4

import cam
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app import mcp_wrapper
from app.db import Database
from app.errors import AppError

logger = logging.getLogger(__name__)

QUEUE = "mcp:discover"
PICKUP_S = 5  # a worker that is alive takes a request at once
TIMEOUT_S = 30  # for the server to answer
_ANSWER_S = TIMEOUT_S + 15


async def discover(redis: Redis, server_id: UUID) -> list[tuple[str, str]]:
    """Updates the stored tools. Returns agents with tools that the server no longer has."""
    request = json.dumps({"id": uuid4().hex, "server_id": str(server_id)})
    answer_key = _answer_key(request)
    await redis.lpush(QUEUE, request)
    try:
        answer = await _wait(redis, answer_key, PICKUP_S)
        if answer is None:
            if await redis.lrem(QUEUE, 1, request):
                message = "The worker for agents is not running, and only it can reach MCP servers"
                raise AppError(503, "no_worker", message)
            answer = await _wait(redis, answer_key, _ANSWER_S)
    except asyncio.CancelledError:
        await redis.lrem(QUEUE, 1, request)
        raise
    if answer is None:
        raise AppError(504, "no_answer", "The worker did not answer in time. Try again.")
    result = json.loads(answer)
    if error := result.get("error"):
        raise AppError(*error)
    return [(agent, tool) for agent, tool in result["missing"]]


async def _wait(redis: Redis, key: str, seconds: float) -> str | None:
    """In short steps, because the Redis client gives up when one command takes 5 seconds."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := await redis.brpop([key], timeout=2):
            return str(found[1])
    return None


async def serve(
    db: Database,
    redis: Redis,
    secrets: cam.SecretBackend,
    stop: asyncio.Event,
    timeout_s: float = TIMEOUT_S,
) -> None:
    """Answers requests until `stop` is set, several at the same time."""
    running: set[asyncio.Task[None]] = set()
    while not stop.is_set():
        try:
            found = await redis.brpop([QUEUE], timeout=1)
        except RedisError:
            logger.exception("Cannot read requests for MCP servers: trying again soon")
            await asyncio.sleep(1)
            continue
        if found:
            task = asyncio.create_task(_answer(db, redis, secrets, str(found[1]), timeout_s))
            running.add(task)
            task.add_done_callback(running.discard)
    for task in running:
        task.cancel()
    await asyncio.gather(*running, return_exceptions=True)


async def _answer(
    db: Database, redis: Redis, secrets: cam.SecretBackend, request: str, timeout_s: float
) -> None:
    result: dict[str, Any]
    try:
        result = {"missing": await _discover(db, secrets, UUID(json.loads(request)["server_id"]), timeout_s)}
    except AppError as exc:
        result = {"error": [exc.status, exc.code, exc.message]}
    except cam.McpError as exc:
        result = {"error": [502, "mcp_failed", str(exc)]}
    except cam.SecretError as exc:
        result = {"error": [422, "invalid_config", str(exc)]}
    except cam.NotFound as exc:
        result = {"error": [404, "not_found", str(exc)]}
    except Exception:
        logger.exception("Asking an MCP server for its tools failed")
        message = "Something went wrong. The details are in the worker log."
        result = {"error": [500, "internal_error", message]}
    async with redis.pipeline() as pipe:
        key = _answer_key(request)
        pipe.lpush(key, json.dumps(result))
        pipe.expire(key, 60)
        await pipe.execute()


async def _discover(
    db: Database, secrets: cam.SecretBackend, server_id: UUID, timeout_s: float
) -> list[cam.mcp.MissingTool]:
    async with db.begin() as session:
        server = await session.get(cam.models.McpServer, server_id)
        if server and server.type == "local" and server.command != mcp_wrapper.COMMAND:
            message = f"MCP server '{server.name}' would run without the wrapper. Save it again."
            raise AppError(422, "not_wrapped", message)
        return (await cam.mcp.discover_tools(session, secrets, server_id, timeout_s)).missing_referenced


def _answer_key(request: str) -> str:
    return f"{QUEUE}:{json.loads(request)['id']}"
