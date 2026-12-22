import logging
from collections.abc import AsyncIterator, Callable
from typing import Any

import cam
import httpx
import pytest
from pydantic import BaseModel

from app.config import Settings
from app.errors import AppError
from app.main import create_app


class Body(BaseModel):
    password: int


@pytest.fixture
async def failing(settings: Settings, client_for: Callable[..., Any]) -> AsyncIterator[httpx.AsyncClient]:
    """No lifespan: these routes need neither database nor Redis."""
    app = create_app(settings)
    errors = {
        "app": AppError(409, "in_use", "Used by 'orders'"),
        "not-found": cam.NotFound("Agent 'x' not found"),
        "config": cam.ConfigError("Agent 'x' cannot run"),
        "crash": RuntimeError("password=hunter2"),
    }

    @app.get("/api/fail/{kind}")
    async def fail(kind: str) -> None:
        raise errors[kind]

    @app.post("/api/body")
    async def body(body: Body) -> None: ...

    async with client_for(app) as client:
        yield client


@pytest.mark.parametrize(
    ("kind", "status", "code", "message"),
    [
        ("app", 409, "in_use", "Used by 'orders'"),
        ("not-found", 404, "not_found", "Agent 'x' not found"),
        ("config", 422, "invalid_config", "Agent 'x' cannot run"),
        ("crash", 500, "internal_error", "Something went wrong. The details are in the server log."),
    ],
)
async def test_error_format(
    failing: httpx.AsyncClient, kind: str, status: int, code: str, message: str
) -> None:
    response = await failing.get(f"/api/fail/{kind}")
    assert response.status_code == status
    assert response.json() == {"error": {"code": code, "message": message}}


async def test_a_crash_is_logged(failing: httpx.AsyncClient, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.ERROR):
        await failing.get("/api/fail/crash")
    assert "GET /api/fail/crash" in caplog.text


async def test_invalid_input_is_explained_but_not_repeated(failing: httpx.AsyncClient) -> None:
    response = await failing.post("/api/body", json={"password": "hunter2"})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert error["message"].startswith("password: ")
    assert "hunter2" not in response.text


async def test_unknown_path(failing: httpx.AsyncClient) -> None:
    response = await failing.get("/api/nope")
    assert (response.status_code, response.json()["error"]["code"]) == (404, "not_found")
