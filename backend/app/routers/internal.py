"""For test runs, not for browsers. The website's server does not forward /internal."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, Request, Response
from pydantic import BaseModel
from sqlalchemy import select

from app.errors import AppError
from app.models import Service, ServiceEnvironment

router = APIRouter(prefix="/internal", include_in_schema=False)


class TokenOut(BaseModel):
    token: str | None  # None: the service needs none


@router.get("/runs/{run_id}/services/{name}/token")
async def get_token(
    run_id: int,
    name: str,
    request: Request,
    response: Response,
    refresh: bool = False,
    x_run_key: Annotated[str, Header()] = "",
) -> TokenOut:
    state = request.app.state
    scope = await state.run_keys.check(run_id, x_run_key)
    if scope is None:
        raise AppError(403, "wrong_run_key", "the run has ended, or its key is wrong")
    async with state.db.session() as session:
        found = await session.scalar(
            select(ServiceEnvironment.id)
            .join(Service, Service.id == ServiceEnvironment.service_id)
            .where(
                Service.name == name,
                Service.product_id == scope.product_id,
                ServiceEnvironment.environment_id == scope.environment_id,
            )
        )
    if found is None:
        raise AppError(404, "not_found", f"{name} is not set up for this environment")
    response.headers["Cache-Control"] = "no-store"
    return TokenOut(token=await state.tokens.get(found, refresh=refresh))
