"""Who may call what, for every route of the app."""

import re
from typing import Any

import httpx
import pytest

from app.auth.crypto import TokenCipher
from app.auth.sessions import SessionStore
from app.models import Role
from tests.conftest import AddUser, make_client

PUBLIC = {"/api/health", "/api/auth/login", "/api/auth/callback", "/api/auth/logout"}


async def test_every_other_route_needs_a_login(client: httpx.AsyncClient, app: Any) -> None:
    checked = 0
    for path, methods in app.openapi()["paths"].items():
        if path in PUBLIC:
            continue
        for method in methods:
            url = re.sub(r"\{\w+\}", "1", path)
            response = await client.request(method, url)
            assert response.status_code == 401, f"{method} {path} is open to everyone"
            assert response.json()["error"]["code"] == "not_signed_in"
            checked += 1
    assert checked


async def test_logout_ends_the_session(user: AddUser, app: Any) -> None:
    client = await user()
    cookie = client.cookies["cft_session"]
    assert (await client.post("/api/auth/logout")).status_code == 204
    async with make_client(app) as thief:
        thief.cookies.set("cft_session", cookie)
        assert (await thief.get("/api/me")).status_code == 401


async def test_logout_without_a_session(client: httpx.AsyncClient) -> None:
    assert (await client.post("/api/auth/logout")).status_code == 204


@pytest.mark.parametrize("origin", [None, "https://evil.example", "null"])
async def test_changes_from_other_sites_are_refused(user: AddUser, origin: str | None) -> None:
    client = await user()
    del client.headers["Origin"]
    headers = {"Origin": origin} if origin else {}
    response = await client.post("/api/auth/logout", headers=headers)
    assert (response.status_code, response.json()["error"]["code"]) == (403, "wrong_origin")
    assert (await client.get("/api/me", headers=headers)).status_code == 200  # reading is harmless


async def test_roles(user: AddUser) -> None:
    for role, status in {Role.viewer: 403, Role.qa: 403, Role.admin: 200}.items():
        client = await user(role)
        assert (await client.get("/api/users")).status_code == status


def test_a_higher_role_includes_the_lower_ones() -> None:
    assert [r.includes(Role.qa) for r in (Role.viewer, Role.qa, Role.admin)] == [False, True, True]


async def test_admins_change_roles_and_it_applies_at_once(user: AddUser) -> None:
    admin, viewer = await user(Role.admin, "ada"), await user(Role.viewer, "bob")
    bob = next(u for u in (await admin.get("/api/users")).json() if u["login"] == "bob")
    response = await admin.put(f"/api/users/{bob['id']}/role", json={"role": "qa"})
    assert (response.status_code, response.json()["role"]) == (200, "qa")
    assert (await viewer.get("/api/me")).json()["role"] == "qa"
    assert (await viewer.put(f"/api/users/{bob['id']}/role", json={"role": "admin"})).status_code == 403


async def test_configured_admins_cannot_be_demoted(user: AddUser) -> None:
    """They would be admins again after their next login, and one admin must remain."""
    admin = await user(Role.admin, "ada")
    own_id = (await admin.get("/api/me")).json()["id"]
    response = await admin.put(f"/api/users/{own_id}/role", json={"role": "viewer"})
    assert (response.status_code, response.json()["error"]["code"]) == (409, "configured_admin")


async def test_role_of_an_unknown_user(user: AddUser) -> None:
    admin = await user(Role.admin)
    url = "/api/users/00000000-0000-0000-0000-000000000000/role"
    assert (await admin.put(url, json={"role": "qa"})).status_code == 404


async def test_session_slides_but_ends_eventually(app: Any) -> None:
    redis, user_id = app.state.redis, "00000000-0000-0000-0000-000000000001"
    store = SessionStore(redis, idle_s=100, max_s=150)
    sid = await store.create(user_id)
    key = store.key(sid)
    assert await redis.exists(key) and sid not in key  # someone who can read Redis cannot use the sessions

    await redis.expire(key, 5)
    assert str(await store.get(sid)) == user_id
    assert 95 <= await redis.ttl(key) <= 100

    short = SessionStore(redis, idle_s=100, max_s=30)
    sid = await short.create(user_id)
    await short.get(sid)
    assert await redis.ttl(short.key(sid)) <= 30
    await store.delete(sid)
    assert await store.get(sid) is None


async def test_session_of_a_deleted_user(app: Any, client: httpx.AsyncClient) -> None:
    sid = await app.state.sessions.create("00000000-0000-0000-0000-000000000002")
    client.cookies.set("cft_session", sid)
    assert (await client.get("/api/me")).status_code == 401


def test_cipher_reads_values_of_older_keys() -> None:
    from cryptography.fernet import Fernet

    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    value = TokenCipher(old).encrypt("gho_x")
    assert TokenCipher(f"{new},{old}").decrypt(value) == "gho_x"
    assert TokenCipher(new).decrypt(value) is None  # key gone: the user signs in again


async def test_gitlab_usernames(user: AddUser) -> None:
    admin, qa = await user(Role.admin, "ada"), await user(Role.qa, "bob")
    bob = next(u for u in (await admin.get("/api/users")).json() if u["login"] == "bob")
    assert bob["gitlab_username"] is None
    url = f"/api/users/{bob['id']}/gitlab"
    answer = await admin.put(url, json={"username": " @bob.b "})
    assert (answer.status_code, answer.json()["gitlab_username"]) == (200, "bob.b")
    assert (await qa.put(url, json={"username": "x"})).status_code == 403
    assert (await admin.put(url, json={"username": "no spaces"})).status_code == 422
    [entry] = (await admin.get("/api/audit-log")).json()
    assert (entry["kind"], entry["name"], entry["details"]) == ("GitLab name", "bob", "bob.b")
    assert (await admin.put(url, json={"username": ""})).json()["gitlab_username"] is None
