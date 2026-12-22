from __future__ import annotations

import logging
import secrets
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Cookie, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert

from app.auth.deps import CurrentUser
from app.auth.github import GitHubOAuth, LoginError
from app.auth.sessions import SESSION_COOKIE
from app.config import Settings
from app.models import Role, User
from app.routers.users import UserOut

router = APIRouter(tags=["auth"])
logger = logging.getLogger(__name__)
LOGIN_COOKIE = "cft_login"
_LOGIN_S = 600


@router.get("/auth/login", status_code=302, response_class=RedirectResponse)
async def login(request: Request, next: str = "/") -> RedirectResponse:
    """`next` is the page of the frontend to show after the login."""
    state = secrets.token_urlsafe(32)
    await request.app.state.redis.set(f"login:{state}", _local_path(next), ex=_LOGIN_S)
    response = RedirectResponse(request.app.state.github.authorize_url(state), 302)
    response.set_cookie(
        LOGIN_COOKIE,
        state,
        max_age=_LOGIN_S,
        path="/api/auth",
        httponly=True,
        samesite="lax",
        secure=_https(request),
    )
    return response


@router.get("/auth/callback", status_code=302, response_class=RedirectResponse)
async def callback(
    request: Request,
    code: str = "",
    state: str = "",
    error: str = "",
    cft_login: Annotated[str, Cookie()] = "",
) -> RedirectResponse:
    """GitHub sends the browser here. Errors go to the login page, because a person is looking."""
    settings: Settings = request.app.state.settings
    try:
        if not state or not secrets.compare_digest(state.encode(), cft_login.encode()):
            raise LoginError("expired")
        path = await request.app.state.redis.getdel(f"login:{state}")
        if path is None:
            raise LoginError("expired")
        if error or not code:
            raise LoginError("denied")
        user = await _sign_in(request, settings, code)
    except LoginError as exc:
        logger.warning("Login failed: %s (%s)", exc.code, exc.__cause__ or "no further details")
        response = RedirectResponse(f"{settings.frontend_origin}/login?{urlencode({'error': exc.code})}", 302)
    else:
        response = RedirectResponse(settings.frontend_origin + path, 302)
        sid = await request.app.state.sessions.create(user.id)
        response.set_cookie(SESSION_COOKIE, sid, httponly=True, samesite="lax", secure=_https(request))
    response.delete_cookie(LOGIN_COOKIE, path="/api/auth")
    return response


async def _sign_in(request: Request, settings: Settings, code: str) -> User:
    github: GitHubOAuth = request.app.state.github
    token = await github.exchange(code)
    profile = await github.user(token)
    is_admin = profile.login.lower() in settings.admin_github_logins
    if settings.allowed_github_org:
        await github.check_member(token, settings.allowed_github_org)
    elif not is_admin:
        raise LoginError("not_member")

    values = {
        "login": profile.login,
        "name": profile.name,
        "avatar_url": profile.avatar_url,
        "token_ciphertext": request.app.state.cipher.encrypt(token),
        "last_login_at": func.now(),
        **({"role": Role.admin} if is_admin else {}),
    }
    async with request.app.state.db.session() as session:
        user: User = await session.scalar(
            insert(User)
            .values(github_id=profile.id, **values)
            .on_conflict_do_update(index_elements=[User.github_id], set_={**values, "updated_at": func.now()})
            .returning(User)
        )
        await session.commit()
    return user


@router.post("/auth/logout", status_code=204)
async def logout(request: Request, cft_session: Annotated[str | None, Cookie()] = None) -> Response:
    if cft_session:
        await request.app.state.sessions.delete(cft_session)
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE)
    return response


@router.get("/me")
async def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)


def _local_path(path: str) -> str:
    """Only paths of the frontend itself. Browsers read "//x" and "/\\x" as another site."""
    local = path.startswith("/") and not path.startswith("//") and "\\" not in path and path.isprintable()
    return path if local else "/"


def _https(request: Request) -> bool:
    callback: str = request.app.state.settings.github_oauth_callback_url
    return callback.startswith("https://")
