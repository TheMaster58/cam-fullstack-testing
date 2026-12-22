from typing import Any

import httpx
from sqlalchemy import text

from app.config import Settings
from app.db import Database
from app.main import create_app
from app.routers.health import check_health
from tests.conftest import make_client

OK = {
    "status": "ok",
    "database": "ok",
    "redis": "ok",
    "migrations": "ok",
    "gitlab": "ok",
    "gitlab_problem": None,
    "gitlab_token_expires": None,
}


async def test_healthy(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/health")
    assert (response.status_code, response.json()) == (200, OK)


async def test_redis_down(settings: Settings) -> None:
    broken = settings.model_copy(update={"redis_url": type(settings.redis_url)("redis://:pw@localhost:1/0")})
    app = create_app(broken)
    async with app.router.lifespan_context(app), make_client(app) as client:
        response = await client.get("/api/health")
    assert (response.status_code, response.json()) == (503, {**OK, "status": "error", "redis": "error"})


async def test_database_down(app: Any) -> None:
    down = Database("postgresql+asyncpg://user:pw@localhost:1/db")
    health = await check_health(down, app.state.redis)
    assert health.model_dump() == {**OK, "status": "error", "database": "error", "migrations": "error"}


async def test_outdated_migrations(empty_db: Database, client: httpx.AsyncClient) -> None:
    async with empty_db.engine.begin() as conn:
        await conn.execute(text("UPDATE cam_alembic_version SET version_num = 'old'"))
    response = await client.get("/api/health")
    assert (response.status_code, response.json()["migrations"]) == (503, "outdated")
