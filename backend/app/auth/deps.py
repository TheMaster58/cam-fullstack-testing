"""What routes use to know who is calling. Every route except the public ones needs one of these."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.sessions import SESSION_COOKIE
from app.errors import AppError
from app.models import Role, User


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.db.session() as session:
        yield session


Db = Annotated[AsyncSession, Depends(get_session)]


async def current_user(request: Request, db: Db) -> User:
    sid = request.cookies.get(SESSION_COOKIE)
    user_id = await request.app.state.sessions.get(sid) if sid else None
    user = await db.get(User, user_id) if user_id else None
    if user is None:
        raise AppError(401, "not_signed_in", "Sign in first")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def require_role(role: Role) -> Callable[[User], User]:
    def check(user: CurrentUser) -> User:
        if not user.role.includes(role):
            raise AppError(403, "forbidden", f"This needs the role '{role}'")
        return user

    return check


Qa = Annotated[User, Depends(require_role(Role.qa))]
Admin = Annotated[User, Depends(require_role(Role.admin))]


def check_origin(request: Request) -> None:
    """Other websites may make a signed-in browser send requests here, but they cannot fake `Origin`."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    if request.headers.get("Origin") != request.app.state.settings.frontend_origin:
        raise AppError(403, "wrong_origin", "This request did not come from the app")
