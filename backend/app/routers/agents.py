from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

import cam
from fastapi import APIRouter
from pydantic import Field, StringConstraints, model_validator
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.audit import record
from app.auth.deps import Admin, CurrentUser, Db
from app.errors import AppError
from app.routers.common import (
    In,
    Out,
    Slug,
    Version,
    check_exist,
    delete_unused,
    find,
    find_version,
    saving,
)

router = APIRouter(prefix="/agents", tags=["agents"])
Agent, AgentTool, AgentSkill = cam.models.Agent, cam.models.AgentTool, cam.models.AgentSkill
AgentScript, AgentSubagent = cam.models.AgentScript, cam.models.AgentSubagent
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class AgentToolRef(In):
    """custom: a tool of this app. builtin: a group of Copilot's tools. mcp: a tool, or `*` for all."""

    kind: Literal["custom", "builtin", "mcp"]
    name: Annotated[str, StringConstraints(min_length=1, max_length=256)]
    mcp_server_id: UUID | None = None

    @model_validator(mode="after")
    def _server(self) -> Self:
        if (self.kind == "mcp") != (self.mcp_server_id is not None):
            raise ValueError("mcp_server_id is needed for tools of an MCP server, and only for them")
        return self


class AgentIn(In):
    name: Slug
    display_name: Short | None = None
    description: str | None = None  # tells other agents what it is good at
    model: Short | None = None  # None: Copilot's default
    reasoning_effort: Annotated[Short, StringConstraints(max_length=32)] | None = None
    prompt_id: UUID | None = None
    pinned_prompt_version_id: UUID | None = None  # None: the prompt's active version
    infer: bool = True  # as a sub-agent: may be used without being asked for by name
    enabled: bool = True
    tools: list[AgentToolRef] = Field(default_factory=list)
    skill_ids: list[UUID] = Field(default_factory=list)
    script_ids: list[UUID] = Field(default_factory=list)
    subagent_ids: list[UUID] = Field(default_factory=list)


class AgentIssue(Out):
    severity: Literal["error", "warning"]  # an agent with errors cannot run
    agent: str
    message: str


class AgentSummary(Out):
    id: UUID
    name: str
    display_name: str | None
    description: str | None
    model: str | None
    enabled: bool
    updated_at: datetime


class AgentOut(AgentSummary):
    reasoning_effort: str | None
    prompt_id: UUID | None
    pinned_prompt_version_id: UUID | None
    infer: bool
    tools: list[AgentToolRef]
    skill_ids: list[UUID]
    script_ids: list[UUID]
    subagent_ids: list[UUID]
    issues: list[AgentIssue]


_LINKS = {"tools", "skill_ids", "script_ids", "subagent_ids"}


@router.get("")
async def list_agents(user: CurrentUser, db: Db) -> list[AgentSummary]:
    return [AgentSummary.model_validate(row) for row in await db.scalars(select(Agent).order_by(Agent.name))]


@router.post("", status_code=201)
async def create_agent(body: AgentIn, admin: Admin, db: Db) -> AgentOut:
    """An agent with problems can be saved, but not run. The answer lists them."""
    await _check_references(db, body)
    async with saving(db, f"Agent '{body.name}'"):
        record(db, admin, "created", "agent", body.name)
        row = Agent(**body.model_dump(exclude=_LINKS))
        db.add(row)
        await db.flush()
        _add_links(db, row.id, body)
    return await _load(db, row.id)


@router.get("/{agent_id}")
async def get_agent(agent_id: UUID, user: CurrentUser, db: Db) -> AgentOut:
    return await _load(db, agent_id)


@router.put("/{agent_id}")
async def update_agent(agent_id: UUID, body: AgentIn, version: Version, admin: Admin, db: Db) -> AgentOut:
    """Replaces the agent with its tools, skills, scripts and sub-agents."""
    row = await find_version(db, Agent, agent_id, "Agent", version)
    if agent_id in body.subagent_ids:
        raise AppError(422, "own_subagent", "An agent cannot be its own sub-agent")
    await _check_references(db, body)
    async with saving(db, f"Agent '{body.name}'"):
        record(db, admin, "changed", "agent", body.name)
        for name, value in body.model_dump(exclude=_LINKS).items():
            setattr(row, name, value)
        for link in (AgentTool, AgentSkill, AgentScript):
            await db.execute(delete(link).where(link.agent_id == agent_id))
        await db.execute(delete(AgentSubagent).where(AgentSubagent.parent_agent_id == agent_id))
        _add_links(db, agent_id, body)
    return await _load(db, agent_id)


@router.delete("/{agent_id}", status_code=204)
async def delete_agent(agent_id: UUID, admin: Admin, db: Db) -> None:
    row = await find(db, Agent, agent_id, "Agent")
    parents = await db.scalars(
        select(Agent.name)
        .join(AgentSubagent, AgentSubagent.parent_agent_id == Agent.id)
        .where(AgentSubagent.child_agent_id == agent_id)
        .order_by(Agent.name)
    )
    pipelines = await db.scalars(
        select(cam.models.Pipeline.name)
        .join(cam.models.PipelineStep)
        .where(cam.models.PipelineStep.agent_id == agent_id)
        .order_by(cam.models.Pipeline.name)
        .distinct()
    )
    users = [*(f"the agent {name}" for name in parents), *(f"the pipeline {name}" for name in pipelines)]
    record(db, admin, "deleted", "agent", row.name)
    await delete_unused(db, Agent, agent_id, f"Agent '{row.name}'", users)


async def _check_references(db: AsyncSession, body: AgentIn) -> None:
    models = cam.models
    servers = [tool.mcp_server_id for tool in body.tools if tool.mcp_server_id]
    pinned = body.pinned_prompt_version_id
    await check_exist(db, models.Prompt, [body.prompt_id] if body.prompt_id else [], "Prompt")
    await check_exist(db, models.PromptVersion, [pinned] if pinned else [], "Prompt version")
    await check_exist(db, models.Skill, body.skill_ids, "Skill")
    await check_exist(db, models.Script, body.script_ids, "Script")
    await check_exist(db, models.Agent, body.subagent_ids, "Agent")
    await check_exist(db, models.McpServer, servers, "MCP server")


def _add_links(db: AsyncSession, agent_id: UUID, body: AgentIn) -> None:
    for kind, server_id, name in dict.fromkeys((t.kind, t.mcp_server_id, t.name) for t in body.tools):
        db.add(AgentTool(agent_id=agent_id, kind=kind, mcp_server_id=server_id, tool_name=name))
    db.add_all(AgentSkill(agent_id=agent_id, skill_id=id) for id in dict.fromkeys(body.skill_ids))
    db.add_all(AgentScript(agent_id=agent_id, script_id=id) for id in dict.fromkeys(body.script_ids))
    for position, id in enumerate(dict.fromkeys(body.subagent_ids), start=1):
        db.add(AgentSubagent(parent_agent_id=agent_id, child_agent_id=id, position=position))


async def _load(db: AsyncSession, agent_id: UUID) -> AgentOut:
    row = await db.scalar(
        select(Agent)
        .where(Agent.id == agent_id)
        .options(
            selectinload(Agent.tools),
            selectinload(Agent.skills),
            selectinload(Agent.scripts),
            selectinload(Agent.subagent_links),
        )
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise AppError(404, "not_found", "Agent not found")
    tools = [AgentToolRef(kind=t.kind, name=t.tool_name, mcp_server_id=t.mcp_server_id) for t in row.tools]
    return AgentOut(
        **AgentSummary.model_validate(row).model_dump(),
        reasoning_effort=row.reasoning_effort,
        prompt_id=row.prompt_id,
        pinned_prompt_version_id=row.pinned_prompt_version_id,
        infer=row.infer,
        tools=sorted(tools, key=lambda t: (t.kind, str(t.mcp_server_id), t.name)),
        skill_ids=[s.id for s in row.skills],
        script_ids=[s.id for s in row.scripts],
        subagent_ids=[link.child_agent_id for link in row.subagent_links],
        issues=[AgentIssue.model_validate(i) for i in await cam.validate_agent(db, agent_id)],
    )
