from __future__ import annotations

from datetime import datetime
from uuid import UUID

import cam
from fastapi import APIRouter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record
from app.auth.deps import Admin, CurrentUser, Db
from app.routers.common import In, Out, Slug, Text, Version, delete_unused, find, find_version, saving

router = APIRouter(prefix="/prompts", tags=["prompts"])
Prompt, PromptVersion, Agent = cam.models.Prompt, cam.models.PromptVersion, cam.models.Agent


class PromptUpdate(In):
    name: Slug
    description: str | None = None


class PromptIn(PromptUpdate):
    content: Text
    note: str | None = None


class PromptVersionIn(In):
    content: Text
    note: str | None = None
    activate: bool = True


class PromptSummary(Out):
    id: UUID
    name: str
    description: str | None
    active_version: int | None
    updated_at: datetime


class PromptVersionOut(Out):
    id: UUID
    version: int
    content: str
    note: str | None
    created_by: str | None
    created_at: datetime


class PromptOut(Out):
    id: UUID
    name: str
    description: str | None
    active_version_id: UUID | None
    updated_at: datetime
    versions: list[PromptVersionOut]  # newest first


@router.get("")
async def list_prompts(user: CurrentUser, db: Db) -> list[PromptSummary]:
    rows = await db.execute(
        select(Prompt, PromptVersion.version)
        .outerjoin(PromptVersion, PromptVersion.id == Prompt.active_version_id)
        .order_by(Prompt.name)
    )
    return [
        PromptSummary(
            id=prompt.id,
            name=prompt.name,
            description=prompt.description,
            active_version=version,
            updated_at=prompt.updated_at,
        )
        for prompt, version in rows
    ]


@router.post("", status_code=201)
async def create_prompt(body: PromptIn, admin: Admin, db: Db) -> PromptOut:
    async with saving(db, f"Prompt '{body.name}'"):
        prompt = await cam.prompts.create_prompt(db, body.name, body.content, admin.login, body.note)
        prompt.description = body.description
        record(db, admin, "created", "prompt", body.name)
    return await _load(db, prompt.id)


@router.get("/{prompt_id}")
async def get_prompt(prompt_id: UUID, user: CurrentUser, db: Db) -> PromptOut:
    return await _load(db, prompt_id)


@router.put("/{prompt_id}")
async def update_prompt(
    prompt_id: UUID, body: PromptUpdate, version: Version, admin: Admin, db: Db
) -> PromptOut:
    """Only the name and description. The text changes by adding a version."""
    row = await find_version(db, Prompt, prompt_id, "Prompt", version)
    async with saving(db, f"Prompt '{body.name}'"):
        row.name, row.description = body.name, body.description
        record(db, admin, "changed", "prompt", body.name)
    return await _load(db, prompt_id)


@router.delete("/{prompt_id}", status_code=204)
async def delete_prompt(prompt_id: UUID, admin: Admin, db: Db) -> None:
    row = await find(db, Prompt, prompt_id, "Prompt")
    agents = await db.scalars(select(Agent.name).where(Agent.prompt_id == prompt_id).order_by(Agent.name))
    record(db, admin, "deleted", "prompt", row.name)
    await delete_unused(db, Prompt, prompt_id, f"Prompt '{row.name}'", [f"the agent {a}" for a in agents])


@router.post("/{prompt_id}/versions", status_code=201)
async def add_version(
    prompt_id: UUID, body: PromptVersionIn, version: Version, admin: Admin, db: Db
) -> PromptOut:
    """Text that equals the active version is not saved again."""
    row = await find_version(db, Prompt, prompt_id, "Prompt", version)
    record(db, admin, "changed", "prompt", row.name, "new text")
    await cam.prompts.create_version(db, prompt_id, body.content, admin.login, body.note, body.activate)
    await db.commit()
    return await _load(db, prompt_id)


@router.post("/{prompt_id}/versions/{version_id}/activate")
async def activate_version(prompt_id: UUID, version_id: UUID, admin: Admin, db: Db) -> PromptOut:
    row = await find(db, Prompt, prompt_id, "Prompt")
    record(db, admin, "changed", "prompt", row.name, "another version is active")
    await cam.prompts.activate(db, prompt_id, version_id)
    await db.commit()
    return await _load(db, prompt_id)


async def _load(db: AsyncSession, prompt_id: UUID) -> PromptOut:
    row = await find(db, Prompt, prompt_id, "Prompt")
    return PromptOut(
        id=row.id,
        name=row.name,
        description=row.description,
        active_version_id=row.active_version_id,
        updated_at=row.updated_at,
        versions=[PromptVersionOut.model_validate(v) for v in await cam.prompts.list_versions(db, prompt_id)],
    )
