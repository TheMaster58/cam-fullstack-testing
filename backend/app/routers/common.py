from __future__ import annotations

from collections.abc import AsyncIterator, Collection
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import Header
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import AppError

# Folder names in Git, and names in Gherkin. They cannot be changed later.
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,62}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


Text = Annotated[str, StringConstraints(pattern=r"\S")]  # kept as it is, but not empty
Version = Annotated[
    str, Header(alias="If-Match", description="`updated_at` of the version that the change is based on")
]


class In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


async def find[Row](db: AsyncSession, model: type[Row], id: UUID, what: str) -> Row:
    row = await db.get(model, id)
    if row is None:
        raise AppError(404, "not_found", f"{what} not found")
    return row


async def find_version[Row](db: AsyncSession, model: type[Row], id: UUID, what: str, version: str) -> Row:
    """The row, locked, if nobody has changed it since `version`. Otherwise their change would be lost."""
    try:
        expected = datetime.fromisoformat(version.strip('"'))
    except ValueError:
        raise AppError(422, "invalid_request", "If-Match: must be the value of `updated_at`") from None
    row: Any = await db.get(model, id, with_for_update=True, populate_existing=True)
    if row is None:
        raise AppError(404, "not_found", f"{what} not found")
    if row.updated_at != expected:
        message = f"{what} '{row.name}' was changed in the meantime. Reload it and try again."
        raise AppError(409, "changed", message)
    row.updated_at = datetime.now(UTC)  # also if only rows that belong to it change
    return row  # type: ignore[no-any-return]


async def check_exist(db: AsyncSession, model: Any, ids: Collection[UUID], what: str) -> None:
    known: set[UUID] = set(await db.scalars(select(model.id).where(model.id.in_(ids)))) if ids else set()
    if missing := [str(id) for id in ids if id not in known]:
        raise AppError(422, "unknown_reference", f"{what} {', '.join(missing)} does not exist")


@asynccontextmanager
async def saving(db: AsyncSession, what: str) -> AsyncIterator[None]:
    """Commits at the end; `what` is for the message if one with this name exists."""
    try:
        yield
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if getattr(exc.orig, "sqlstate", None) != "23505":
            raise
        raise AppError(409, "already_exists", f"{what} already exists") from None


async def add_unique(db: AsyncSession, row: Any, what: str) -> None:
    """Add and commit; `what` is for the message if one with this name exists."""
    async with saving(db, what):
        db.add(row)


async def delete_unused(db: AsyncSession, model: Any, id: UUID, what: str, users: list[str]) -> None:
    """Refuses if there are `users`. The database deletes what belongs to the row."""
    if users:
        raise in_use(what, users)
    try:
        await db.execute(delete(model).where(model.id == id))
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise in_use(what, ["something that was added just now"]) from None


def in_use(what: str, users: list[str]) -> AppError:
    return AppError(409, "in_use", f"{what} is used by {', '.join(users)}")
