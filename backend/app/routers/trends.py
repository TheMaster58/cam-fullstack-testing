from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import Date, Integer, cast, func, select

from app.auth.deps import CurrentUser, Db
from app.models import JobKind, Product, ResultStatus, Run, RunStatus, TestResult, TestSuite
from app.routers.runs import NamedRef

router = APIRouter(prefix="/trends", tags=["trends"])
_LONGEST_LIST = 10
_RAN = TestResult.status.in_([ResultStatus.passed, ResultStatus.flaky, ResultStatus.failed])


class DayOut(BaseModel):
    day: date  # UTC. Days without runs are missing.
    runs: int
    passed: int  # scenarios, with the flaky ones
    failed: int


class ScenarioOut(BaseModel):
    product: NamedRef
    project: str
    feature_path: str
    scenario_name: str
    runs: int  # in which it was carried out
    flaky: int  # how often it only passed when it was repeated
    average_ms: int
    last_run_id: int


class TrendsOut(BaseModel):
    days: list[DayOut]
    flaky: list[ScenarioOut]
    slowest: list[ScenarioOut]


@router.get("")
async def get_trends(
    user: CurrentUser,
    db: Db,
    product_id: UUID | None = None,
    environment_id: UUID | None = None,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> TrendsOut:
    """How tests did in the last days, today included. Runs that were stopped or broken do not count."""
    today = datetime.now(UTC).date()
    where = [
        Run.kind == JobKind.execute,
        Run.status.in_([RunStatus.passed, RunStatus.failed]),
        Run.finished_at >= datetime.combine(today - timedelta(days=days - 1), time(), UTC),
        _RAN,
    ]
    if product_id:
        where.append(TestSuite.product_id == product_id)
    if environment_id:
        where.append(Run.environment_id == environment_id)

    day = cast(func.timezone("UTC", Run.finished_at), Date)
    failed = func.count().filter(TestResult.status == ResultStatus.failed)
    per_day = await db.execute(
        select(day, func.count(Run.id.distinct()), func.count() - failed, failed)
        .select_from(TestResult)
        .join(Run, Run.id == TestResult.run_id)
        .join(TestSuite, TestSuite.id == Run.suite_id)
        .where(*where)
        .group_by(day)
        .order_by(day)
    )

    flaky = func.count().filter(TestResult.status == ResultStatus.flaky)
    average = cast(func.round(func.avg(TestResult.duration_ms)), Integer)
    scenario = (TestResult.project, TestResult.feature_path, TestResult.scenario_name)
    scenarios = (
        select(Product, *scenario, func.count(), flaky, average, func.max(Run.id))
        .select_from(TestResult)
        .join(Run, Run.id == TestResult.run_id)
        .join(TestSuite, TestSuite.id == Run.suite_id)
        .join(Product, Product.id == TestSuite.product_id)
        .where(*where)
        .group_by(Product.id, *scenario)
        .limit(_LONGEST_LIST)
    )
    names = ("project", "feature_path", "scenario_name", "runs", "flaky", "average_ms", "last_run_id")

    async def load(query: object) -> list[ScenarioOut]:
        return [
            ScenarioOut(product=NamedRef.model_validate(product), **dict(zip(names, rest, strict=True)))
            for product, *rest in await db.execute(query)  # type: ignore[call-overload]
        ]

    return TrendsOut(
        days=[DayOut(day=d, runs=runs, passed=good, failed=bad) for d, runs, good, bad in per_day],
        flaky=await load(scenarios.having(flaky > 0).order_by(flaky.desc(), TestResult.scenario_name)),
        slowest=await load(scenarios.order_by(average.desc(), TestResult.scenario_name)),
    )
