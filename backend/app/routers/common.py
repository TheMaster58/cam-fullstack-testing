from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import AppError

# Folder names in Git, and names in Gherkin. They cannot be changed later.
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,62}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


async def find[Row](db: AsyncSession, model: type[Row], id: UUID, what: str) -> Row:
    row = await db.get(model, id)
    if row is None:
        raise AppError(404, "not_found", f"{what} not found")
    return row


async def add_unique(db: AsyncSession, row: Any, what: str) -> None:
    """Add and commit; `what` is for the message if one with this name exists."""
    db.add(row)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if getattr(exc.orig, "sqlstate", None) != "23505":
            raise
        raise AppError(409, "already_exists", f"{what} already exists") from None


def in_use(what: str, users: list[str]) -> AppError:
    return AppError(409, "in_use", f"{what} is used by {', '.join(users)}")
