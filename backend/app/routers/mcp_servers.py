from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Any, Literal, Self
from urllib.parse import urlsplit
from uuid import UUID

import cam
from fastapi import APIRouter, Request
from pydantic import Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app import discovery, mcp_wrapper
from app.audit import record
from app.auth.deps import Admin, CurrentUser, Db
from app.credentials import find_credentials
from app.errors import AppError
from app.models import Role, User
from app.routers.common import In, Out, Slug, Text, Version, delete_unused, find, find_version, saving

router = APIRouter(prefix="/mcp-servers", tags=["mcp-servers"])
McpServer, McpTool, Agent, AgentTool = (
    cam.models.McpServer,
    cam.models.McpTool,
    cam.models.Agent,
    cam.models.AgentTool,
)


class McpServerIn(In):
    """local: `command`, `args` and `env`. http and sse: `url` and `headers`."""

    name: Slug
    description: str | None = None
    type: Literal["local", "http", "sse"]
    command: Text | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    url: Text | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    timeout_ms: Annotated[int, Field(gt=0, le=3_600_000)] | None = None  # for each call of a tool
    enabled: bool = True

    @model_validator(mode="after")
    def _complete(self) -> Self:
        if self.type == "local":
            if not self.command:
                raise ValueError("a local server needs a command")
            self.url, self.headers = None, {}
        else:
            if not self.url:
                raise ValueError(f"a server of type {self.type} needs a url")
            self.command, self.args, self.env = None, [], {}
            _check_url(self.url)
        for name in self.env:
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                raise ValueError(f"variable {name}: use letters, digits and '_'")
            if name.upper().startswith(("LD_", "GLIBC_")):
                raise ValueError(f"variable {name} is not allowed")  # works before mcp_wrapper does
        for name, value in self.headers.items():
            if not re.fullmatch(r"[A-Za-z0-9!#$%&'*+.^_`|~-]+", name) or not value.isprintable():
                raise ValueError(f"header {name!r} has characters that are not allowed")
        if found := find_credentials(self.args, self.url, self.env, self.headers):
            raise ValueError(
                f"{', '.join(found)}: this looks like a password or token. "
                "Save it as a secret and write ${secret:NAME}"
            )
        return self


def _check_url(value: str) -> None:
    try:
        url = urlsplit(re.sub(r"\$\{secret:[^}]*\}", "x", value))
        valid = url.scheme in ("http", "https") and url.hostname and (url.port or True)
    except ValueError:
        valid = False
    if not valid or not value.isprintable() or " " in value:
        raise ValueError("url must look like https://host/path")


class McpToolOut(Out):
    name: str
    description: str | None
    input_schema: dict[str, Any]


class McpServerOut(Out):
    """The settings (command to timeout_ms) are None for everybody but admins."""

    id: UUID
    name: str
    description: str | None
    type: str
    enabled: bool
    command: str | None
    args: list[str] | None
    env: dict[str, str] | None
    url: str | None
    headers: dict[str, str] | None
    timeout_ms: int | None
    tools: list[McpToolOut]  # at the last discovery
    updated_at: datetime


class MissingToolOut(Out):
    agent: str
    tool: str


class DiscoveryOut(Out):
    tools: list[McpToolOut]
    missing: list[MissingToolOut]  # agents have them, but the server does not


@router.get("")
async def list_mcp_servers(user: CurrentUser, db: Db) -> list[McpServerOut]:
    return await _load(db, user)


@router.post("", status_code=201)
async def create_mcp_server(body: McpServerIn, request: Request, admin: Admin, db: Db) -> McpServerOut:
    row = McpServer()
    await _fill(row, body, request, db)
    async with saving(db, f"MCP server '{body.name}'"):
        record(db, admin, "created", "MCP server", body.name)
        db.add(row)
    return await _one(db, admin, row.id)


@router.get("/{server_id}")
async def get_mcp_server(server_id: UUID, user: CurrentUser, db: Db) -> McpServerOut:
    return await _one(db, user, server_id)


@router.put("/{server_id}")
async def update_mcp_server(
    server_id: UUID, body: McpServerIn, version: Version, request: Request, admin: Admin, db: Db
) -> McpServerOut:
    """Known tools are kept until the next discovery."""
    row = await find_version(db, McpServer, server_id, "MCP server", version)
    async with saving(db, f"MCP server '{body.name}'"):
        await _fill(row, body, request, db)
        record(db, admin, "changed", "MCP server", body.name)
    return await _one(db, admin, server_id)


@router.delete("/{server_id}", status_code=204)
async def delete_mcp_server(server_id: UUID, admin: Admin, db: Db) -> None:
    row = await find(db, McpServer, server_id, "MCP server")
    agents = await db.scalars(
        select(Agent.name)
        .join(AgentTool)
        .where(AgentTool.mcp_server_id == server_id)
        .order_by(Agent.name)
        .distinct()
    )
    users = [f"the agent {name}" for name in agents]
    record(db, admin, "deleted", "MCP server", row.name)
    await delete_unused(db, McpServer, server_id, f"MCP server '{row.name}'", users)


@router.post("/{server_id}/discover")
async def discover_tools(server_id: UUID, request: Request, admin: Admin, db: Db) -> DiscoveryOut:
    """Asks the server for its tools. The worker for agents must be running."""
    await find(db, McpServer, server_id, "MCP server")
    await db.close()  # this can take a while
    missing = await discovery.discover(request.app.state.redis, server_id)
    tools = await db.scalars(select(McpTool).where(McpTool.server_id == server_id).order_by(McpTool.name))
    return DiscoveryOut(
        tools=[McpToolOut.model_validate(tool) for tool in tools],
        missing=[MissingToolOut(agent=agent, tool=tool) for agent, tool in missing],
    )


async def _fill(row: cam.models.McpServer, body: McpServerIn, request: Request, db: AsyncSession) -> None:
    used = cam.secrets.find_placeholders([body.args, body.url, body.env, body.headers])
    known = {s.name for s in await request.app.state.secrets.list_names(db)}
    if missing := sorted(used - known):
        raise AppError(422, "unknown_secret", f"There is no secret named {', '.join(missing)}")
    for name, value in body.model_dump().items():
        setattr(row, name, value)
    if body.command:
        row.command, row.args = mcp_wrapper.wrap(body.command, body.args, body.env)


async def _one(db: AsyncSession, user: User, server_id: UUID) -> McpServerOut:
    if found := await _load(db, user, server_id):
        return found[0]
    raise AppError(404, "not_found", "MCP server not found")


async def _load(db: AsyncSession, user: User, server_id: UUID | None = None) -> list[McpServerOut]:
    query = (
        select(McpServer)
        .options(selectinload(McpServer.tools))
        .order_by(McpServer.name)
        .execution_options(populate_existing=True)
    )
    if server_id:
        query = query.where(McpServer.id == server_id)
    is_admin = user.role == Role.admin
    return [_out(row, is_admin) for row in await db.scalars(query)]


def _out(row: cam.models.McpServer, is_admin: bool) -> McpServerOut:
    out = McpServerOut.model_validate(row)
    if not is_admin:
        hidden = ("command", "args", "env", "url", "headers", "timeout_ms")
        return out.model_copy(update=dict.fromkeys(hidden))
    if row.command == mcp_wrapper.COMMAND:
        command, args = mcp_wrapper.unwrap(row.args)
        return out.model_copy(update={"command": command, "args": args})
    return out
