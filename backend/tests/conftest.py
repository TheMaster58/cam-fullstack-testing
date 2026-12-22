"""Shared fixtures. TEST_DATABASE_URL comes from the environment or backend/.env."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from dotenv import load_dotenv
from fastapi import FastAPI
from sqlalchemy import text

from app.config import Settings
from app.db import Database
from app.main import create_app

load_dotenv(Path(__file__).parent.parent / ".env")


@pytest.fixture(scope="session")
def settings() -> Settings:
    url = os.environ["TEST_DATABASE_URL"]
    assert "test" in url.rsplit("/", 1)[-1], "refusing to empty a database that is not a test database"
    return Settings(
        _env_file=None,
        database_url=url,
        redis_url=os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
        cam_secret_key=Fernet.generate_key().decode(),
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
async def app(settings: Settings) -> AsyncIterator[FastAPI]:
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
def client_for() -> Callable[[FastAPI], Any]:
    def make(app: FastAPI) -> httpx.AsyncClient:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        return httpx.AsyncClient(transport=transport, base_url="http://test")

    return make


@pytest.fixture
async def client(app: FastAPI, client_for: Callable[[FastAPI], Any]) -> AsyncIterator[httpx.AsyncClient]:
    async with client_for(app) as client:
        yield client
