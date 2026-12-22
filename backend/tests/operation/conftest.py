from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

from app.events import append_event
from app.models import JobKind, ResultStatus, Run, RunEvent, RunStatus, TestResult
from tests.execute.conftest import World, world

AddRun = Callable[..., Awaitable[int]]
__all__ = ["world"]


@pytest.fixture
def add_run(world: World) -> AddRun:
    """A finished execute run. `results`: scenario -> status, or (status, duration in ms)."""

    async def add(
        suite: Any,
        results: dict[str, Any] | None = None,
        *,
        days_ago: float = 0,
        status: RunStatus = RunStatus.passed,
        environment: Any = None,
        events: tuple[str, ...] = (),
    ) -> int:
        when = datetime.now(UTC) - timedelta(days=days_ago)
        me = await world.ok("GET", "/me")
        async with world.app.state.db.begin() as session:
            run = Run(
                kind=JobKind.execute,
                suite_id=UUID(suite["id"]),
                environment_id=UUID((environment or world.qa)["id"]),
                status=status,
                created_at=when,
                finished_at=None if status.active else when,
                triggered_by=UUID(me["id"]),
            )
            session.add(run)
            await session.flush()
            for name, value in (results or {}).items():
                result, ms = value if isinstance(value, tuple) else (value, 100)
                session.add(
                    TestResult(
                        run_id=run.id,
                        project="api",
                        feature_path="products/orders/features/all.feature",
                        feature_name="Orders",
                        scenario_name=name,
                        tags=[],
                        status=ResultStatus(result),
                        duration_ms=ms,
                        retries=0,
                        attachments=[],
                    )
                )
            for type in events:
                id = await append_event(session, run.id, type, {})
                (await session.get_one(RunEvent, id)).created_at = when
            return run.id

    return add
