from __future__ import annotations

from typing import Any

import cam
from fastapi import APIRouter

from app.auth.deps import CurrentUser
from app.routers.common import Out

router = APIRouter(prefix="/tools", tags=["tools"])


class CustomToolOut(Out):
    name: str
    description: str
    input_schema: dict[str, Any]


class BuiltinToolOut(Out):
    name: str
    description: str
    risky: bool  # warn before switching it on


class ToolsOut(Out):
    """What an agent can be given, besides the tools of MCP servers."""

    custom: list[CustomToolOut]
    builtin: list[BuiltinToolOut]


@router.get("")
async def list_tools(user: CurrentUser) -> ToolsOut:
    return ToolsOut(
        custom=[CustomToolOut.model_validate(tool) for tool in cam.registry.list()],
        builtin=[
            BuiltinToolOut(name=g.group, description=g.description, risky=g.risky)
            for g in cam.builtins.catalog()
            if not g.automatic  # CAM adds those when an agent needs them
        ],
    )
