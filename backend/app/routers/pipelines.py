from __future__ import annotations

from datetime import datetime
from uuid import UUID

import cam
from fastapi import APIRouter
from pydantic import Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.audit import record
from app.auth.deps import Admin, CurrentUser, Db
from app.errors import AppError
from app.models import Run, RunStatus, TestSuite
from app.routers.common import (
    In,
    Name,
    Out,
    Slug,
    Text,
    Version,
    check_exist,
    delete_unused,
    find,
    find_version,
    saving,
)

router = APIRouter(prefix="/pipelines", tags=["pipelines"])
Agent, Pipeline, PipelineStep = cam.models.Agent, cam.models.Pipeline, cam.models.PipelineStep


class PipelineStepIn(In):
    name: Name
    agent_id: UUID
    input_template: Text = cam.models.DEFAULT_INPUT_TEMPLATE  # {input} and {previous} are filled in
    requires_approval: bool = True


class PipelineIn(In):
    name: Slug
    description: str | None = None
    steps: list[PipelineStepIn] = Field(min_length=1)  # in this order


class PipelineStepOut(Out):
    position: int  # from 1
    name: str
    agent_id: UUID
    agent_name: str
    input_template: str
    requires_approval: bool


class PipelineOut(Out):
    id: UUID
    name: str
    description: str | None
    steps: list[PipelineStepOut]
    updated_at: datetime


@router.get("")
async def list_pipelines(user: CurrentUser, db: Db) -> list[PipelineOut]:
    return await _load(db)


@router.post("", status_code=201)
async def create_pipeline(body: PipelineIn, admin: Admin, db: Db) -> PipelineOut:
    await check_exist(db, Agent, [s.agent_id for s in body.steps], "Agent")
    async with saving(db, f"Pipeline '{body.name}'"):
        record(db, admin, "created", "pipeline", body.name)
        row = Pipeline(name=body.name, description=body.description)
        db.add(row)
        await db.flush()
        _add_steps(db, row.id, body)
    return await _one(db, row.id)


@router.get("/{pipeline_id}")
async def get_pipeline(pipeline_id: UUID, user: CurrentUser, db: Db) -> PipelineOut:
    return await _one(db, pipeline_id)


@router.put("/{pipeline_id}")
async def update_pipeline(
    pipeline_id: UUID, body: PipelineIn, version: Version, admin: Admin, db: Db
) -> PipelineOut:
    """Replaces the steps."""
    row = await find_version(db, Pipeline, pipeline_id, "Pipeline", version)
    await _check_not_running(db, row)
    await check_exist(db, Agent, [s.agent_id for s in body.steps], "Agent")
    async with saving(db, f"Pipeline '{body.name}'"):
        row.name, row.description = body.name, body.description
        record(db, admin, "changed", "pipeline", body.name)
        await db.execute(delete(PipelineStep).where(PipelineStep.pipeline_id == pipeline_id))
        _add_steps(db, pipeline_id, body)
    return await _one(db, pipeline_id)


@router.delete("/{pipeline_id}", status_code=204)
async def delete_pipeline(pipeline_id: UUID, admin: Admin, db: Db) -> None:
    row = await find(db, Pipeline, pipeline_id, "Pipeline")
    await db.refresh(row, with_for_update=True)
    await _check_not_running(db, row)
    suites = await db.scalars(select(TestSuite.name).where(TestSuite.pipeline_id == pipeline_id))
    users = [f"suite '{name}'" for name in suites]
    record(db, admin, "deleted", "pipeline", row.name)
    await delete_unused(db, Pipeline, pipeline_id, f"Pipeline '{row.name}'", users)


async def _check_not_running(db: AsyncSession, row: cam.models.Pipeline) -> None:
    """Runs refer to the positions of steps.

    The caller has locked the pipeline. A new run refers to it, so it cannot be added until we are done.
    """
    active = [status for status in RunStatus if status.active]
    runs = await db.scalars(
        select(Run.id).where(Run.pipeline_id == row.id, Run.status.in_(active)).order_by(Run.id)
    )
    if ids := list(runs):
        names = ", ".join(f"#{id}" for id in ids)
        message = f"Pipeline '{row.name}' cannot change while it is used by run {names}"
        raise AppError(409, "run_active", message)


def _add_steps(db: AsyncSession, pipeline_id: UUID, body: PipelineIn) -> None:
    for position, step in enumerate(body.steps, start=1):
        db.add(PipelineStep(pipeline_id=pipeline_id, position=position, **step.model_dump()))


async def _one(db: AsyncSession, pipeline_id: UUID) -> PipelineOut:
    if found := await _load(db, pipeline_id):
        return found[0]
    raise AppError(404, "not_found", "Pipeline not found")


async def _load(db: AsyncSession, pipeline_id: UUID | None = None) -> list[PipelineOut]:
    query = (
        select(Pipeline)
        .options(selectinload(Pipeline.steps).selectinload(PipelineStep.agent))
        .order_by(Pipeline.name)
        .execution_options(populate_existing=True)
    )
    if pipeline_id:
        query = query.where(Pipeline.id == pipeline_id)
    return [
        PipelineOut(
            id=row.id,
            name=row.name,
            description=row.description,
            updated_at=row.updated_at,
            steps=[
                PipelineStepOut(
                    position=s.position,
                    name=s.name,
                    agent_id=s.agent_id,
                    agent_name=s.agent.name,
                    input_template=s.input_template,
                    requires_approval=s.requires_approval,
                )
                for s in row.steps
            ],
        )
        for row in await db.scalars(query)
    ]
