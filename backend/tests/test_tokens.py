"""One token per service and environment, shared by everybody who needs it."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from app.auth.crypto import TokenCipher
from app.errors import AppError
from app.models import AuthType, Environment, Product, Service, ServiceEnvironment, ServiceKind
from app.tokens import RunKeys, Tokens

SECRET = "client-secret-7f3a"


class LoginServer:
    def __init__(self) -> None:
        self.requests: list[str] = []
        self.delay = 0.0
        self.expires_in: Any = 3600
        self.broken = False

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request.content.decode())
        number = len(self.requests)
        await asyncio.sleep(self.delay)
        if self.broken:
            return httpx.Response(401, json={"error": "invalid_client", "error_description": SECRET})
        return httpx.Response(200, json={"access_token": f"token-{number}", "expires_in": self.expires_in})


@pytest.fixture
def login() -> LoginServer:
    return LoginServer()


class World:
    """A product with one service in two environments."""

    def __init__(self, app: Any, login: LoginServer) -> None:
        self.app, self.login, self.redis = app, login, app.state.redis
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(login.handle))
        self.tokens = self.worker()

    def worker(self, **options: Any) -> Tokens:
        """Another process has its own object, but the same Redis."""
        state = self.app.state
        return Tokens(state.db, state.redis, state.secrets, state.cipher, self.http, **options)

    async def create(self) -> None:
        async with self.app.state.db.begin() as session:
            await self.app.state.secrets.set(session, "ORDERS", SECRET)
            await self.app.state.secrets.set(session, "FIXED", "fixed-token")
            self.product = Product(slug="orders", name="Orders")
            self.qa = Environment(slug="qa", name="QA", sort_order=1)
            self.uat = Environment(slug="uat", name="UAT", sort_order=2)
            session.add_all([self.product, self.qa, self.uat])
            await session.flush()
            self.service = Service(product_id=self.product.id, name="orders-api", kind=ServiceKind.api)
            session.add(self.service)
            await session.flush()
            self.in_qa = self.settings(self.qa)
            self.in_uat = self.settings(self.uat)
            session.add_all([self.in_qa, self.in_uat])

    def settings(self, environment: Environment, **values: Any) -> ServiceEnvironment:
        defaults = {
            "base_url": "https://orders.test",
            "auth_type": AuthType.client_credentials,
            "token_url": "https://login.test/token",
            "client_id": "cft",
            "auth_secret": "ORDERS",
        }
        return ServiceEnvironment(
            service_id=self.service.id, environment_id=environment.id, **defaults | values
        )

    async def change(self, row: ServiceEnvironment, **values: Any) -> None:
        async with self.app.state.db.begin() as session:
            current = await session.get_one(ServiceEnvironment, row.id)
            for name, value in values.items():
                setattr(current, name, value)

    async def keys(self) -> list[str]:
        return [key async for key in self.redis.scan_iter(f"token:{self.in_qa.id}:*")]


@pytest.fixture
async def world(app: Any, login: LoginServer) -> AsyncIterator[World]:
    world = World(app, login)
    await world.create()
    yield world
    await world.http.aclose()


async def test_everybody_gets_the_same_token(world: World, login: LoginServer) -> None:
    login.delay = 0.2
    workers = [world.worker() for _ in range(4)]
    found = await asyncio.gather(*(w.get(world.in_qa.id) for w in workers for _ in range(5)))
    assert set(found) == {"token-1"} and len(login.requests) == 1
    assert await world.tokens.get(world.in_qa.id) == "token-1"
    assert await world.tokens.get(world.in_uat.id) == "token-2"  # environments never share


async def test_redis_does_not_reveal_the_token(world: World) -> None:
    await world.tokens.get(world.in_qa.id)
    [key] = await world.keys()
    assert "token-1" not in await world.redis.get(key)
    other = TokenCipher("A" * 43 + "=")  # after the secret key was replaced
    state = world.app.state
    tokens = Tokens(state.db, state.redis, state.secrets, other, world.http)
    assert await tokens.get(world.in_qa.id) == "token-2"


@pytest.mark.parametrize(
    ("expires_in", "override", "cached_s"),
    [
        (3600, None, 3540),
        (100, None, 50),  # short ones are shared for half of their life
        (1, None, None),
        (0, None, None),
        (None, None, 240),  # the server does not say: 5 minutes
        ("soon", None, 240),
        ("600", None, 540),
        (3600, 200, 140),
    ],
)
async def test_how_long_a_token_is_kept(
    world: World, login: LoginServer, expires_in: Any, override: int | None, cached_s: int | None
) -> None:
    login.expires_in = expires_in
    await world.change(world.in_qa, token_ttl_override_s=override)
    assert await world.tokens.get(world.in_qa.id) == "token-1"
    keys = await world.keys()
    if cached_s is None:
        assert keys == []
    else:
        assert cached_s - 3 <= await world.redis.ttl(keys[0]) <= cached_s


async def test_many_refreshes_are_one_request(world: World, login: LoginServer) -> None:
    tokens = world.worker(refresh_pause_s=0.6)
    assert await tokens.get(world.in_qa.id) == "token-1"
    await asyncio.sleep(0.7)
    login.delay = 0.1
    found = await asyncio.gather(*(tokens.get(world.in_qa.id, refresh=True) for _ in range(20)))
    assert set(found) == {"token-2"} and len(login.requests) == 2
    assert await tokens.get(world.in_qa.id) == "token-2"
    await asyncio.sleep(0.7)
    assert await tokens.get(world.in_qa.id, refresh=True) == "token-3"


async def test_a_worker_dies_while_it_fetches(world: World, login: LoginServer) -> None:
    login.delay = 60
    dying = asyncio.create_task(world.worker(lock_s=1).get(world.in_qa.id))
    while not login.requests:  # noqa: ASYNC110
        await asyncio.sleep(0.01)
    [lock] = [k async for k in world.redis.scan_iter(f"lock:token:{world.in_qa.id}:*")]
    owner = await world.redis.get(lock)
    dying.cancel()
    await asyncio.gather(dying, return_exceptions=True)
    await world.redis.set(lock, owner, px=700)  # a process that is killed does not give it back
    login.delay = 0
    assert await asyncio.wait_for(world.worker(lock_s=1).get(world.in_qa.id), 3) == "token-2"


async def test_a_broken_login_server_is_not_asked_again_and_again(world: World, login: LoginServer) -> None:
    login.broken, login.delay = True, 0.1
    tokens = world.worker(refresh_pause_s=0.6)
    found = await asyncio.gather(*(tokens.get(world.in_qa.id) for _ in range(20)), return_exceptions=True)
    assert len(login.requests) == 1
    for error in found:
        assert isinstance(error, AppError) and error.status == 502
        assert "invalid_client" in error.message and SECRET not in error.message
    login.broken = False
    await asyncio.sleep(0.7)
    assert await tokens.get(world.in_qa.id) == "token-2"


async def test_changed_settings_need_a_new_token(world: World, login: LoginServer) -> None:
    await world.tokens.get(world.in_qa.id)
    await world.change(world.in_qa, base_url="https://moved.test")
    assert await world.tokens.get(world.in_qa.id) == "token-1"  # has nothing to do with the login
    await world.change(world.in_qa, scope="orders.read")
    assert await world.tokens.get(world.in_qa.id) == "token-2"
    async with world.app.state.db.begin() as session:
        await world.app.state.secrets.set(session, "ORDERS", "replaced")
    assert await world.tokens.get(world.in_qa.id) == "token-3"
    assert "client_secret=replaced" in login.requests[-1]


async def test_other_kinds_of_login(world: World, login: LoginServer) -> None:
    fixed = {"auth_type": AuthType.static_bearer, "auth_secret": "FIXED"}
    await world.change(world.in_qa, **fixed)
    assert await world.tokens.get(world.in_qa.id) == "fixed-token"
    assert await world.tokens.get(world.in_qa.id, refresh=True) == "fixed-token"
    assert await world.keys() == []
    for kind in (AuthType.none, AuthType.ui_login):
        await world.change(world.in_qa, auth_type=kind, auth_secret=None)
        assert await world.tokens.get(world.in_qa.id) is None
    await world.change(world.in_qa, enabled=False)
    with pytest.raises(AppError, match="switched off"):
        await world.tokens.get(world.in_qa.id)
    with pytest.raises(AppError) as caught:
        await world.tokens.get(uuid4())
    assert caught.value.status == 404
    assert login.requests == []


# The endpoint for test runs


@pytest.fixture
def keys(app: Any) -> RunKeys:
    return app.state.run_keys  # type: ignore[no-any-return]


@pytest.fixture
def endpoint(world: World, client: httpx.AsyncClient) -> Any:
    world.app.state.tokens = world.tokens

    async def ask(run_id: int, key: str | None, name: str = "orders-api", query: str = "") -> httpx.Response:
        headers = {"X-Run-Key": key} if key is not None else {}
        return await client.get(f"/internal/runs/{run_id}/services/{name}/token{query}", headers=headers)

    return ask


def ids(world: World) -> tuple[UUID, UUID]:
    return world.product.id, world.qa.id


async def test_a_run_gets_its_tokens(world: World, keys: RunKeys, endpoint: Any) -> None:
    key = await keys.create(901, *ids(world), ttl_s=60)
    answer = await endpoint(901, key)
    assert (answer.status_code, answer.json()) == (200, {"token": "token-1"})
    assert answer.headers["cache-control"] == "no-store"
    assert (await endpoint(901, key, query="?refresh=1")).json() == {"token": "token-1"}  # just fetched
    await world.change(world.in_qa, auth_type=AuthType.none)
    assert (await endpoint(901, key)).json() == {"token": None}
    assert (await endpoint(901, key, "nope")).status_code == 404


async def test_only_with_the_key_of_this_run(world: World, keys: RunKeys, endpoint: Any) -> None:
    key = await keys.create(901, *ids(world), ttl_s=60)
    other = await keys.create(902, world.product.id, world.uat.id, ttl_s=60)
    for run_id, given in (
        (901, None),
        (901, ""),
        (901, "x"),
        (901, other),
        (902, key),
        (903, key),
        (901, "ü"),
    ):
        answer = await endpoint(run_id, given.encode() if given else given)
        assert answer.status_code == 403, (run_id, given)
        assert "token-" not in answer.text
    stored = await world.redis.get("run-key:901")
    assert key not in stored
    assert 50 < await world.redis.ttl("run-key:901") <= 60
    await keys.revoke(901)
    assert (await endpoint(901, key)).status_code == 403
    assert (await endpoint(902, other)).status_code == 200


async def test_the_endpoint_is_not_part_of_the_public_api(app: Any) -> None:
    assert not any("internal" in path for path in app.openapi()["paths"])


async def test_the_reason_is_passed_on(
    world: World, keys: RunKeys, endpoint: Any, login: LoginServer
) -> None:
    login.broken = True
    key = await keys.create(901, *ids(world), ttl_s=60)
    answer = await endpoint(901, key)
    assert answer.status_code == 502
    assert answer.json()["error"]["message"].startswith("the login server said invalid_client")
