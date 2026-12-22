from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on

from app.auth.deps import CurrentUser, Db
from app.models import JobKind, ResultStatus, Run, RunStatus, TestSuite

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


class CellOut(BaseModel):
    """How a product is doing in an environment, according to the newest run of each of its suites."""

    product_id: UUID
    environment_id: UUID
    passed: int  # scenarios, with the flaky ones
    failed: int
    errors: int  # runs that could not be carried out
    last_run_id: int
    finished_at: datetime


@router.get("")
async def get_dashboard(user: CurrentUser, db: Db) -> list[CellOut]:
    rows = await db.execute(
        select(Run, TestSuite.product_id)
        .join(TestSuite, TestSuite.id == Run.suite_id)
        .where(
            Run.kind == JobKind.execute,
            Run.status.in_([RunStatus.passed, RunStatus.failed, RunStatus.error]),
        )
        .ext(distinct_on(Run.suite_id, Run.environment_id))
        .order_by(Run.suite_id, Run.environment_id, Run.id.desc())
    )
    cells: dict[tuple[UUID, UUID], CellOut] = {}
    for run, product_id in rows:
        assert run.environment_id and run.finished_at
        totals = run.totals or {}
        cell = cells.setdefault(
            (product_id, run.environment_id),
            CellOut(
                product_id=product_id,
                environment_id=run.environment_id,
                passed=0,
                failed=0,
                errors=0,
                last_run_id=run.id,
                finished_at=run.finished_at,
            ),
        )
        cell.passed += totals.get(ResultStatus.passed, 0) + totals.get(ResultStatus.flaky, 0)
        cell.failed += totals.get(ResultStatus.failed, 0)
        cell.errors += run.status == RunStatus.error
        if run.id > cell.last_run_id:
            cell.last_run_id, cell.finished_at = run.id, run.finished_at
    return list(cells.values())
