"""The API. Start it with: uv run uvicorn app.main:create_app --factory --reload"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import APIRouter, Depends, FastAPI
from redis.asyncio import Redis

from app import logs
from app.auth.crypto import TokenCipher
from app.auth.deps import check_origin
from app.auth.github import GitHubOAuth
from app.auth.sessions import SessionStore
from app.cam_setup import running_cam
from app.config import Settings, get_settings
from app.db import Database, migrate
from app.errors import install_error_handlers
from app.git_host.base import GitHost
from app.git_host.source import RepoSource
from app.routers import (
    agents,
    audit_log,
    auth,
    dashboard,
    environments,
    files,
    health,
    internal,
    mcp_servers,
    notifications,
    pipelines,
    products,
    prompts,
    runs,
    scripts,
    secrets,
    services,
    skills,
    steps,
    suites,
    tools,
    trends,
    users,
    webhooks,
)
from app.tokens import RunKeys, Tokens


def create_app(
    settings: Settings | None = None,
    *,
    github_transport: httpx.AsyncBaseTransport | None = None,
    service_transport: httpx.AsyncBaseTransport | None = None,
    git_host: GitHost | None = None,
) -> FastAPI:
    """The transports and `git_host` replace the network in tests."""
    settings = settings or get_settings()
    if settings.log_format == "json":
        logs.setup("json")
    logs.hide_keys()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        url = settings.database_url.get_secret_value()
        await migrate(url)
        app.state.db = Database(url)
        app.state.redis = Redis.from_url(settings.redis_url.get_secret_value(), decode_responses=True)
        app.state.sessions = SessionStore(app.state.redis)
        app.state.cipher = TokenCipher(settings.cam_secret_key.get_secret_value())
        try:
            async with (
                running_cam(settings) as app.state.secrets,
                httpx.AsyncClient(transport=github_transport, timeout=10) as http,
                httpx.AsyncClient(transport=service_transport, timeout=10) as services_http,
                httpx.AsyncClient(verify=settings.gitlab_verify(), timeout=30) as gitlab_http,
            ):
                app.state.git_host = git_host or settings.gitlab(gitlab_http)
                app.state.repo = RepoSource(
                    settings.data_dir / "api/repo", app.state.git_host, settings.git_identity
                )
                app.state.services_http = services_http
                app.state.run_keys = RunKeys(app.state.redis)
                app.state.tokens = Tokens(
                    app.state.db, app.state.redis, app.state.secrets, app.state.cipher, services_http
                )
                app.state.github = GitHubOAuth(
                    http,
                    settings.github_client_id,
                    settings.github_client_secret.get_secret_value(),
                    settings.github_oauth_callback_url,
                )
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
    app.state.settings = settings
    install_error_handlers(app)
    api = APIRouter(prefix="/api", dependencies=[Depends(check_origin)])
    for module in (
        health,
        auth,
        users,
        environments,
        products,
        files,
        services,
        secrets,
        suites,
        runs,
        steps,
        dashboard,
        trends,
        notifications,
        audit_log,
        agents,
        prompts,
        skills,
        scripts,
        mcp_servers,
        tools,
        pipelines,
    ):
        api.include_router(module.router)
    app.include_router(api)
    app.include_router(internal.router)
    app.include_router(webhooks.router)  # GitLab sends no `Origin`
    return app
