from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Request
from pydantic import BaseModel, StringConstraints

from app.audit import record
from app.auth.deps import Admin, Db
from app.environments import secret_users
from app.routers.common import In, in_use

router = APIRouter(prefix="/secrets", tags=["secrets"])


class SecretIn(In):
    value: Annotated[str, StringConstraints(min_length=1)]
    description: str | None = None  # None keeps the current one


class SecretOut(BaseModel):
    """Never the value: it can be replaced, but not read."""

    name: str
    description: str | None
    updated_at: datetime
    used_by: list[str]


@router.get("")
async def list_secrets(request: Request, admin: Admin, db: Db) -> list[SecretOut]:
    users = await secret_users(db)
    return [
        SecretOut(
            name=s.name, description=s.description, updated_at=s.updated_at, used_by=users.get(s.name, [])
        )
        for s in await request.app.state.secrets.list_names(db)
    ]


@router.put("/{name}", status_code=204)
async def set_secret(name: str, body: SecretIn, request: Request, admin: Admin, db: Db) -> None:
    known = {s.name for s in await request.app.state.secrets.list_names(db)}
    record(db, admin, "changed" if name in known else "created", "secret", name)
    await request.app.state.secrets.set(db, name, body.value, body.description)
    await db.commit()


@router.delete("/{name}", status_code=204)
async def delete_secret(name: str, request: Request, admin: Admin, db: Db) -> None:
    if users := (await secret_users(db)).get(name):
        raise in_use(f"Secret '{name}'", users)
    record(db, admin, "deleted", "secret", name)
    await request.app.state.secrets.delete(db, name)
    await db.commit()
