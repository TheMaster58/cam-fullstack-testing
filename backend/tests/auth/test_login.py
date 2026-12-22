from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy import select

from app.config import Settings
from app.main import create_app
from app.models import User
from tests.conftest import ORIGIN, make_client
from tests.fake_github import TOKEN, FakeGitHub


async def start(client: httpx.AsyncClient, next: str = "/") -> str:
    """Click "Sign in". Returns the state that GitHub sends back."""
    response = await client.get("/api/auth/login", params={"next": next})
    assert response.status_code == 302
    query = parse_qs(urlsplit(response.headers["Location"]).query)
    return query["state"][0]


async def finish(client: httpx.AsyncClient, state: str, code: str = "good-code") -> str:
    response = await client.get("/api/auth/callback", params={"code": code, "state": state})
    assert response.status_code == 302
    return response.headers["Location"]


async def signed_in(client: httpx.AsyncClient) -> bool:
    return (await client.get("/api/me")).status_code == 200


async def test_login_sends_the_user_to_github(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/auth/login")
    url = urlsplit(response.headers["Location"])
    query = parse_qs(url.query)
    assert f"{url.scheme}://{url.netloc}{url.path}" == "https://github.com/login/oauth/authorize"
    assert query["client_id"] == ["client-id"]
    assert query["redirect_uri"] == ["http://localhost:8000/api/auth/callback"]
    assert query["scope"] == ["read:user user:email read:org"]
    assert "client-secret" not in response.headers["Location"]


async def test_full_login(client: httpx.AsyncClient, app: Any) -> None:
    assert await finish(client, await start(client, next="/runs/142?tab=log")) == f"{ORIGIN}/runs/142?tab=log"
    me = await client.get("/api/me")
    assert me.json() == {
        "id": me.json()["id"],
        "login": "grace",
        "name": "Grace",
        "avatar_url": "https://avatars.example/7",
        "role": "viewer",
    }
    async with app.state.db.session() as session:
        user = (await session.scalars(select(User))).one()
    assert user.token_ciphertext and TOKEN not in user.token_ciphertext
    assert app.state.cipher.decrypt(user.token_ciphertext) == TOKEN
    assert user.last_login_at is not None


async def test_session_cookie(client: httpx.AsyncClient) -> None:
    response = await client.get(
        "/api/auth/callback", params={"code": "good-code", "state": await start(client)}
    )
    cookie = next(c for c in response.headers.get_list("Set-Cookie") if c.startswith("cft_session="))
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Path=/" in cookie
    assert "Secure" not in cookie  # the callback in these tests is http


async def test_cookies_are_secure_with_https(settings: Settings, github: FakeGitHub, app: Any) -> None:
    https = settings.model_copy(update={"github_oauth_callback_url": "https://x.example/api/auth/callback"})
    secure_app = create_app(https, github_transport=httpx.MockTransport(github.handle))
    async with secure_app.router.lifespan_context(secure_app), make_client(secure_app) as client:
        response = await client.get("/api/auth/login")
    assert "Secure" in response.headers["Set-Cookie"]


async def test_signing_in_again_updates_the_user_and_keeps_the_role(
    client: httpx.AsyncClient, app: Any, github: FakeGitHub
) -> None:
    await finish(client, await start(client))
    async with app.state.db.session() as session:
        (await session.scalars(select(User))).one().role = "qa"
        await session.commit()
    github.user["login"] = "grace-hopper"
    await finish(client, await start(client))
    me = (await client.get("/api/me")).json()
    assert (me["login"], me["role"]) == ("grace-hopper", "qa")


async def test_configured_admins_become_admin(client: httpx.AsyncClient, github: FakeGitHub) -> None:
    github.user["login"] = "ADA"  # GitHub logins ignore case
    await finish(client, await start(client))
    assert (await client.get("/api/me")).json()["role"] == "admin"


async def test_state_works_once(client: httpx.AsyncClient) -> None:
    state = await start(client)
    await finish(client, state)
    client.cookies.set("cft_login", state)
    assert await finish(client, state) == f"{ORIGIN}/login?error=expired"


async def test_state_of_another_browser_is_refused(client: httpx.AsyncClient, app: Any) -> None:
    """Otherwise someone could make you sign in to their account."""
    async with make_client(app) as attacker:
        state = await start(attacker)
    assert await finish(client, state) == f"{ORIGIN}/login?error=expired"
    assert not await signed_in(client)


async def test_unknown_state_and_missing_parameters(client: httpx.AsyncClient) -> None:
    client.cookies.set("cft_login", "made-up")
    assert await finish(client, "made-up") == f"{ORIGIN}/login?error=expired"
    response = await client.get("/api/auth/callback")
    assert response.headers["Location"] == f"{ORIGIN}/login?error=expired"


async def test_user_presses_cancel_at_github(client: httpx.AsyncClient) -> None:
    state = await start(client)
    response = await client.get("/api/auth/callback", params={"error": "access_denied", "state": state})
    assert response.headers["Location"] == f"{ORIGIN}/login?error=denied"


@pytest.mark.parametrize(
    ("membership", "error"),
    [
        (httpx.Response(404), "not_member"),
        (httpx.Response(200, json={"state": "pending"}), "not_member"),
        (httpx.Response(403), "approval_needed"),
        (httpx.Response(502), "github_unavailable"),
    ],
)
async def test_organization_members_only(
    client: httpx.AsyncClient, app: Any, github: FakeGitHub, membership: httpx.Response, error: str
) -> None:
    github.membership = membership
    assert await finish(client, await start(client)) == f"{ORIGIN}/login?error={error}"
    assert not await signed_in(client)
    async with app.state.db.session() as session:
        assert (await session.scalars(select(User))).all() == []


async def test_bad_code_and_github_down(client: httpx.AsyncClient, github: FakeGitHub) -> None:
    assert await finish(client, await start(client), code="bad") == f"{ORIGIN}/login?error=expired"
    github.down = True
    assert await finish(client, await start(client)) == f"{ORIGIN}/login?error=github_unavailable"


@pytest.mark.parametrize(("login", "allowed"), [("ada", True), ("grace", False)])
async def test_without_an_organization_only_admins_sign_in(
    settings: Settings, github: FakeGitHub, app: Any, login: str, allowed: bool
) -> None:
    github.user["login"] = login
    no_org = settings.model_copy(update={"allowed_github_org": None})
    other = create_app(no_org, github_transport=httpx.MockTransport(github.handle))
    async with other.router.lifespan_context(other), make_client(other) as client:
        target = await finish(client, await start(client))
        assert target == (f"{ORIGIN}/" if allowed else f"{ORIGIN}/login?error=not_member")
        assert await signed_in(client) == allowed
    assert not any("orgs" in path for path in github.paths)


@pytest.mark.parametrize(
    "next", ["https://evil.example", "//evil.example", "/\\evil.example", "evil", "/\t/evil.example", ""]
)
async def test_login_never_leads_to_another_site(client: httpx.AsyncClient, next: str) -> None:
    assert await finish(client, await start(client, next=next)) == f"{ORIGIN}/"
