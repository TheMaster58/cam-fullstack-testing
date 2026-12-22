from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import Field
from sqlalchemy import select

from app.auth.deps import Admin, Db
from app.models import AuditEntry
from app.routers.common import Out

router = APIRouter(prefix="/audit-log", tags=["audit-log"])


class AuditOut(Out):
    id: int
    created_at: datetime
    user: str = Field(validation_alias="user_login")  # as it was at that time
    action: str  # created, changed or deleted
    kind: str
    name: str
    details: str


@router.get("")
async def get_audit_log(
    admin: Admin,
    db: Db,
    before: int | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[AuditOut]:
    """Changes to the configuration, secrets and roles, the newest first. `before`: the last id you have."""
    query = select(AuditEntry).order_by(AuditEntry.id.desc()).limit(limit)
    if before is not None:
        query = query.where(AuditEntry.id < before)
    return [AuditOut.model_validate(row) for row in await db.scalars(query)]
