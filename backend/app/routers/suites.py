from __future__ import annotations

from typing import Annotated
from uuid import UUID

import cam
from fastapi import APIRouter, Request
from pydantic import AfterValidator, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import orchestrator
from app.audit import record
from app.auth.deps import CurrentUser, Db, Qa
from app.environments import resolve_services
from app.errors import AppError
from app.execute import check_allowed
from app.jobs import enqueue
from app.limits import check_limits
from app.models import Environment, JobKind, Product, Run, SuiteKind, TestSuite
from app.routers.common import In, Name, Out, add_unique, find, in_use
from app.routers.runs import RunOut, load_runs
from app.tags import check_tags

router = APIRouter(prefix="/suites", tags=["suites"])


def _tags(value: str) -> str:
    check_tags(value.strip())
    return value.strip()


class SuiteUpdate(In):
    name: Name
    kind: SuiteKind
    tag_expression: Annotated[str, Field(max_length=500), AfterValidator(_tags)] = ""
    default_environment_id: UUID | None = None
    destructive: bool = False
    pipeline_id: UUID | None = None  # the agents that write its tests
    spec: Annotated[str, Field(max_length=50_000)] = ""  # what they should test


class SuiteIn(SuiteUpdate):
    product_id: UUID


class SuiteOut(Out):
    id: UUID
    product_id: UUID
    name: str
    kind: SuiteKind
    tag_expression: str
    default_environment_id: UUID | None
    destructive: bool
    pipeline_id: UUID | None
    spec: str


class GenerateIn(In):
    environment_id: UUID | None = None  # None: the suite's default
    instructions: Annotated[str, Field(max_length=20_000)] = ""  # added to the suite's spec


class RunIn(In):
    environment_id: UUID | None = None  # None: the suite's default
    ref: Annotated[str, Field(min_length=1, max_length=255)] | None = None  # None: the main branch


@router.get("")
async def list_suites(user: CurrentUser, db: Db, product_id: UUID | None = None) -> list[SuiteOut]:
    query = select(TestSuite).order_by(TestSuite.name)
    if product_id:
        query = query.where(TestSuite.product_id == product_id)
    return [SuiteOut.model_validate(row) for row in await db.scalars(query)]


@router.post("", status_code=201)
async def create_suite(body: SuiteIn, user: Qa, db: Db) -> SuiteOut:
    await find(db, Product, body.product_id, "Product")
    await _check_references(db, body)
    row = TestSuite(**body.model_dump(), created_by=user.id)
    record(db, user, "created", "suite", body.name)
    await add_unique(db, row, f"Suite '{body.name}'")
    return SuiteOut.model_validate(row)


async def _check_references(db: AsyncSession, body: SuiteUpdate) -> None:
    if body.default_environment_id:
        await find(db, Environment, body.default_environment_id, "Environment")
    if body.pipeline_id:
        await find(db, cam.models.Pipeline, body.pipeline_id, "Pipeline")


@router.get("/{suite_id}")
async def get_suite(suite_id: UUID, user: CurrentUser, db: Db) -> SuiteOut:
    return SuiteOut.model_validate(await find(db, TestSuite, suite_id, "Suite"))


@router.put("/{suite_id}")
async def update_suite(suite_id: UUID, body: SuiteUpdate, user: Qa, db: Db) -> SuiteOut:
    row = await find(db, TestSuite, suite_id, "Suite")
    await _check_references(db, body)
    for name, value in body.model_dump().items():
        setattr(row, name, value)
    record(db, user, "changed", "suite", body.name)
    await add_unique(db, row, f"Suite '{body.name}'")
    return SuiteOut.model_validate(row)


@router.delete("/{suite_id}", status_code=204)
async def delete_suite(suite_id: UUID, user: Qa, db: Db) -> None:
    row = await find(db, TestSuite, suite_id, "Suite")
    if count := await db.scalar(select(func.count()).where(Run.suite_id == suite_id)):
        raise in_use(f"Suite '{row.name}'", [f"{count} runs"])
    await db.delete(row)
    record(db, user, "deleted", "suite", row.name)
    try:
        await db.commit()
    except IntegrityError:  # a run was started just now
        raise in_use(f"Suite '{row.name}'", ["a run"]) from None


@router.post("/{suite_id}/runs", status_code=201)
async def start_run(suite_id: UUID, body: RunIn, request: Request, user: Qa, db: Db) -> RunOut:
    """Runs the suite's tests from the branch or commit `ref`."""
    suite = await find(db, TestSuite, suite_id, "Suite")
    environment = await _environment(db, suite, body.environment_id)
    check_allowed(suite, environment)
    await resolve_services(db, suite.product_id, environment.id)
    settings = request.app.state.settings
    ref = body.ref or settings.gitlab_default_branch
    repo = await request.app.state.repo.newest()
    commit_sha = await repo.resolve(ref)
    await check_limits(db, user, settings)
    run = Run(
        kind=JobKind.execute,
        suite_id=suite.id,
        environment_id=environment.id,
        ref=ref,
        commit_sha=commit_sha,
        triggered_by=user.id,
    )
    db.add(run)
    await db.flush()
    await enqueue(db, JobKind.execute, run.id)
    await db.commit()
    [out] = await load_runs(db, Run.id == run.id)
    return out


@router.post("/{suite_id}/generate", status_code=201)
async def generate(suite_id: UUID, body: GenerateIn, request: Request, user: Qa, db: Db) -> RunOut:
    """Lets the agents of the suite's pipeline write tests. People review the result of each step."""
    suite = await find(db, TestSuite, suite_id, "Suite")
    environment = await _environment(db, suite, body.environment_id)
    await check_limits(db, user, request.app.state.settings)
    run = await orchestrator.start_generate(db, suite, environment, user, body.instructions)
    await db.commit()
    [out] = await load_runs(db, Run.id == run.id)
    return out


async def _environment(db: AsyncSession, suite: TestSuite, chosen: UUID | None) -> Environment:
    environment_id = chosen or suite.default_environment_id
    if environment_id is None:
        raise AppError(422, "no_environment", "Choose an environment: the suite has no default")
    return await find(db, Environment, environment_id, "Environment")
