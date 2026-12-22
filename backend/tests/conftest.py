"""Shared fixtures. TEST_DATABASE_URL comes from the environment or backend/.env."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Awaitable, Callable
from itertools import count
from pathlib import Path

import cam
import httpx
import pytest
from cryptography.fernet import Fernet
from dotenv import dotenv_values
from fastapi import FastAPI
from sqlalchemy import text

from app.auth.sessions import SESSION_COOKIE
from app.config import Settings
from app.db import Base, Database
from app.main import create_app
from app.models import Role, User
from tests.fake_github import FakeGitHub
from tests.fake_services import FakeServices

AddUser = Callable[..., Awaitable[httpx.AsyncClient]]
_github_ids = count(1000)

ORIGIN = "http://localhost:5173"
# Only these two: tests must not find the developer's own settings, such as a GitLab token.
for name, value in dotenv_values(Path(__file__).parent.parent / ".env").items():
    if name in ("TEST_DATABASE_URL", "REDIS_URL") and value:
        os.environ.setdefault(name, value)


@pytest.fixture(scope="session")
def settings() -> Settings:
    url = os.environ["TEST_DATABASE_URL"]
    assert "test" in url.rsplit("/", 1)[-1], "refusing to empty a database that is not a test database"
    return Settings(
        _env_file=None,
        database_url=url,
        redis_url=os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
        cam_secret_key=Fernet.generate_key().decode(),
        github_client_id="client-id",
        github_client_secret="client-secret",
        github_oauth_callback_url="http://localhost:8000/api/auth/callback",
        frontend_origin=ORIGIN,
        admin_github_logins="Ada",
        allowed_github_org="acme",
    )


@pytest.fixture
async def empty_db(settings: Settings) -> AsyncIterator[Database]:
    """Empty before the test, and again after it: other tests expect to migrate it themselves."""
    db = Database(settings.database_url.get_secret_value())
    await drop_everything(db)
    yield db
    await drop_everything(db)
    await db.dispose()


async def drop_everything(db: Database) -> None:
    async with db.engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))


@pytest.fixture
def github() -> FakeGitHub:
    return FakeGitHub()


@pytest.fixture
def services() -> FakeServices:
    return FakeServices()


@pytest.fixture
async def app(settings: Settings, github: FakeGitHub, services: FakeServices) -> AsyncIterator[FastAPI]:
    """A running app with empty tables, a fake GitHub and fake services under test."""
    app = create_app(
        settings,
        github_transport=httpx.MockTransport(github.handle),
        service_transport=httpx.MockTransport(services.handle),
    )
    async with app.router.lifespan_context(app):
        async with app.state.db.engine.begin() as conn:
            tables = [*Base.metadata.tables, *cam.Base.metadata.tables]
            await conn.execute(text(f"TRUNCATE {', '.join(tables)} CASCADE"))
        yield app


@pytest.fixture
def user(app: FastAPI) -> AddUser:
    """`await user(Role.qa)` creates a signed-in user and returns their client."""

    async def add(role: Role = Role.viewer, login: str = "") -> httpx.AsyncClient:
        async with app.state.db.session() as session:
            row = User(github_id=next(_github_ids), login=login or f"{role}-user", role=role)
            session.add(row)
            await session.commit()
        client = make_client(app)
        client.cookies.set(SESSION_COOKIE, await app.state.sessions.create(row.id))
        return client

    return add


def make_client(app: FastAPI) -> httpx.AsyncClient:
    """Behaves like the frontend in a browser: keeps cookies and sends its origin."""
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(
        transport=transport, base_url="http://localhost:8000", headers={"Origin": ORIGIN}
    )


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with make_client(app) as client:
        yield client
