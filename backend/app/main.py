"""The API. Start it with: uv run uvicorn app.main:create_app --factory --reload"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from redis.asyncio import Redis

from app.config import Settings, get_settings
from app.db import Database, migrate
from app.errors import install_error_handlers
from app.routers import health


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        url = settings.database_url.get_secret_value()
        await migrate(url)
        app.state.db = Database(url)
        app.state.redis = Redis.from_url(settings.redis_url.get_secret_value(), decode_responses=True)
        try:
            yield
        finally:
            await app.state.redis.aclose()
            await app.state.db.dispose()

    app = FastAPI(
        title="CAM Fullstack Testing",
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    install_error_handlers(app)
    api = APIRouter(prefix="/api")
    api.include_router(health.router)
    app.include_router(api)
    return app
