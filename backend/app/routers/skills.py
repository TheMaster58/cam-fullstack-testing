from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

import cam
from fastapi import APIRouter
from pydantic import AfterValidator, Field
from sqlalchemy import select

from app.audit import record
from app.auth.deps import Admin, CurrentUser, Db
from app.routers.common import In, Out, Slug, Text, Version, add_unique, delete_unused, find, find_version

router = APIRouter(prefix="/skills", tags=["skills"])
Skill, Agent, AgentSkill = cam.models.Skill, cam.models.Agent, cam.models.AgentSkill


def _files(files: dict[str, str]) -> dict[str, str]:
    for path in files:
        inside = path.isprintable() and not any(c in path for c in "\\:")
        if not inside or any(part in ("", ".", "..") for part in path.split("/")):
            raise ValueError(f"file {path!r}: use a path inside the skill's folder, such as examples/api.md")
        if path.lower() == "skill.md":
            raise ValueError("file SKILL.md is written from the content")
    return files


class SkillIn(In):
    name: Slug
    description: Text  # tells the agent when to use it
    content: Text
    files: Annotated[dict[str, str], AfterValidator(_files)] = Field(default_factory=dict)  # path -> text


class SkillOut(Out):
    id: UUID
    name: str
    description: str
    content: str
    files: dict[str, str]
    updated_at: datetime


@router.get("")
async def list_skills(user: CurrentUser, db: Db) -> list[SkillOut]:
    return [SkillOut.model_validate(row) for row in await db.scalars(select(Skill).order_by(Skill.name))]


@router.post("", status_code=201)
async def create_skill(body: SkillIn, admin: Admin, db: Db) -> SkillOut:
    row = Skill(**body.model_dump())
    record(db, admin, "created", "skill", body.name)
    await add_unique(db, row, f"Skill '{body.name}'")
    return SkillOut.model_validate(row)


@router.get("/{skill_id}")
async def get_skill(skill_id: UUID, user: CurrentUser, db: Db) -> SkillOut:
    return SkillOut.model_validate(await find(db, Skill, skill_id, "Skill"))


@router.put("/{skill_id}")
async def update_skill(skill_id: UUID, body: SkillIn, version: Version, admin: Admin, db: Db) -> SkillOut:
    row = await find_version(db, Skill, skill_id, "Skill", version)
    for name, value in body.model_dump().items():
        setattr(row, name, value)
    record(db, admin, "changed", "skill", body.name)
    await add_unique(db, row, f"Skill '{body.name}'")
    return SkillOut.model_validate(row)


@router.delete("/{skill_id}", status_code=204)
async def delete_skill(skill_id: UUID, admin: Admin, db: Db) -> None:
    row = await find(db, Skill, skill_id, "Skill")
    agents = await db.scalars(
        select(Agent.name).join(AgentSkill).where(AgentSkill.skill_id == skill_id).order_by(Agent.name)
    )
    record(db, admin, "deleted", "skill", row.name)
    await delete_unused(db, Skill, skill_id, f"Skill '{row.name}'", [f"the agent {a}" for a in agents])
