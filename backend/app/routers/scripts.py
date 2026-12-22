from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

import cam
from fastapi import APIRouter
from pydantic import Field
from sqlalchemy import select

from app.audit import record
from app.auth.deps import Admin, CurrentUser, Db
from app.models import Role, User
from app.routers.common import In, Out, Slug, Text, Version, add_unique, delete_unused, find, find_version

router = APIRouter(prefix="/scripts", tags=["scripts"])
Script, Agent, AgentScript = cam.models.Script, cam.models.Agent, cam.models.AgentScript


class ScriptIn(In):
    name: Slug
    description: str | None = None
    interpreter: Literal["python", "bash", "node"]
    content: Text
    timeout_s: int = Field(300, ge=1, le=3600)


class ScriptOut(Out):
    id: UUID
    name: str
    description: str | None
    interpreter: str
    content: str | None  # None: only admins may see it
    timeout_s: int
    updated_at: datetime


def _out(row: cam.models.Script, user: User) -> ScriptOut:
    out = ScriptOut.model_validate(row)
    return out if user.role == Role.admin else out.model_copy(update={"content": None})


@router.get("")
async def list_scripts(user: CurrentUser, db: Db) -> list[ScriptOut]:
    return [_out(row, user) for row in await db.scalars(select(Script).order_by(Script.name))]


@router.post("", status_code=201)
async def create_script(body: ScriptIn, admin: Admin, db: Db) -> ScriptOut:
    row = Script(**body.model_dump())
    record(db, admin, "created", "script", body.name)
    await add_unique(db, row, f"Script '{body.name}'")
    return _out(row, admin)


@router.get("/{script_id}")
async def get_script(script_id: UUID, user: CurrentUser, db: Db) -> ScriptOut:
    return _out(await find(db, Script, script_id, "Script"), user)


@router.put("/{script_id}")
async def update_script(script_id: UUID, body: ScriptIn, version: Version, admin: Admin, db: Db) -> ScriptOut:
    row = await find_version(db, Script, script_id, "Script", version)
    for name, value in body.model_dump().items():
        setattr(row, name, value)
    record(db, admin, "changed", "script", body.name)
    await add_unique(db, row, f"Script '{body.name}'")
    return _out(row, admin)


@router.delete("/{script_id}", status_code=204)
async def delete_script(script_id: UUID, admin: Admin, db: Db) -> None:
    row = await find(db, Script, script_id, "Script")
    agents = await db.scalars(
        select(Agent.name).join(AgentScript).where(AgentScript.script_id == script_id).order_by(Agent.name)
    )
    record(db, admin, "deleted", "script", row.name)
    await delete_unused(db, Script, script_id, f"Script '{row.name}'", [f"the agent {a}" for a in agents])
