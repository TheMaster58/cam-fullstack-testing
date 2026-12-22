from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select

from app.audit import record
from app.auth.deps import Admin, Db
from app.errors import AppError
from app.models import Role, User

router = APIRouter(prefix="/users", tags=["users"])


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    login: str
    name: str | None
    avatar_url: str | None
    role: Role


class RoleIn(BaseModel):
    role: Role


@router.get("")
async def list_users(admin: Admin, db: Db) -> list[UserOut]:
    users = await db.scalars(select(User).order_by(func.lower(User.login)))
    return [UserOut.model_validate(user) for user in users]


@router.put("/{user_id}/role")
async def set_role(user_id: UUID, body: RoleIn, request: Request, admin: Admin, db: Db) -> UserOut:
    user = await db.get(User, user_id)
    if user is None:
        raise AppError(404, "not_found", "User not found")
    if body.role != Role.admin and user.login.lower() in request.app.state.settings.admin_github_logins:
        raise AppError(409, "configured_admin", f"{user.login} is an admin by ADMIN_GITHUB_LOGINS")
    if body.role != user.role:
        record(db, admin, "changed", "role", user.login, f"{user.role} → {body.role}")
    user.role = body.role
    await db.commit()
    return UserOut.model_validate(user)
