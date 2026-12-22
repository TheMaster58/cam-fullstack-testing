"""One format for every error: {"error": {"code": ..., "message": ...}}."""

from __future__ import annotations

import logging
from http import HTTPStatus

import cam
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

logger = logging.getLogger(__name__)


class AppError(Exception):
    """An error the user should see. `code` is for programs, `message` for people."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def app_error(request: Request, exc: AppError) -> JSONResponse:
        return _response(exc.status, exc.code, exc.message)

    @app.exception_handler(cam.NotFound)
    async def not_found(request: Request, exc: cam.NotFound) -> JSONResponse:
        return _response(404, "not_found", str(exc))

    @app.exception_handler(cam.SecretNotFound)
    async def secret_not_found(request: Request, exc: cam.SecretNotFound) -> JSONResponse:
        return _response(404, "not_found", str(exc))

    @app.exception_handler(cam.SecretError)
    @app.exception_handler(cam.ConfigError)
    async def invalid_config(request: Request, exc: cam.CamError) -> JSONResponse:
        return _response(422, "invalid_config", str(exc))

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        # FastAPI's own answer repeats the input, which may be a password.
        lines = [f"{'.'.join(map(str, e['loc'][1:])) or e['loc'][0]}: {e['msg']}" for e in exc.errors()]
        return _response(422, "invalid_request", "; ".join(lines))

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        code = HTTPStatus(exc.status_code).phrase.lower().replace(" ", "_")
        response = _response(exc.status_code, code, str(exc.detail))
        response.headers.update(exc.headers or {})
        return response

    @app.exception_handler(Exception)
    async def crash(request: Request, exc: Exception) -> JSONResponse:
        logger.error("%s %s failed", request.method, request.url.path, exc_info=exc)
        message = "Something went wrong. The details are in the server log."
        return _response(500, "internal_error", message)


def _response(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status)
