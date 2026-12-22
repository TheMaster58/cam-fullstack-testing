"""Create the pipeline bdd-test-writer with its agents, prompts and skills. It can be repeated: only what is
missing is created. What exists and is different stays as it is, and the difference is shown.

docker compose run --rm api python -m app.scripts.seed
"""

from __future__ import annotations

import asyncio
import difflib
import logging
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

import cam
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app import discovery, mcp_wrapper
from app.config import SettingsError, get_settings
from app.db import Database
from app.errors import AppError

models = cam.models
SEED = Path(__file__).parents[2] / "seed"
AUTHOR = "seed"
SERVER = "playwright"
# Explained in docs/trial-notes.md. The image has a link to its Chromium.
MCP_ARGS = [
    "--headless",
    "--isolated",
    "--no-sandbox",
    *("--storage-state", "../private/state.json"),  # see agent_workspace.prepare
    *("--output-dir", ".playwright-mcp"),
    *("--executable-path", "/usr/local/bin/agent-chromium"),
]
# Not those that run code, read cookies and tokens, or send files.
MCP_TOOLS = [
    "browser_click",
    "browser_close",
    "browser_console_messages",
    "browser_fill_form",
    "browser_find",
    "browser_handle_dialog",
    "browser_hover",
    "browser_navigate",
    "browser_navigate_back",
    "browser_press_key",
    "browser_select_option",
    "browser_snapshot",
    "browser_tabs",
    "browser_type",
    "browser_wait_for",
]


@dataclass(frozen=True)
class _Agent:
    name: str
    description: str
    builtin: tuple[str, ...] = ("files.read", "files.write")
    custom: tuple[str, ...] = ()
    browser: bool = False
    skills: tuple[str, ...] = ()
    subagents: tuple[str, ...] = ()


_AGENTS = [
    _Agent(
        "ui-explorer",
        "Opens pages of the website under test and describes them, their elements and what happens in a flow",
        builtin=("files.read",),
        browser=True,
    ),
    _Agent("test-planner", "Plans which scenarios are worth testing", skills=("bdd-style-guide",)),
    _Agent(
        "bdd-writer",
        "Writes features and steps from a plan, runs them and fixes them",
        custom=("call_api", "run_playwright"),
        browser=True,
        skills=("api-steps-catalog", "bdd-style-guide", "playwright-locators"),
        subagents=("ui-explorer",),
    ),
    _Agent(
        "test-reviewer",
        "Checks the quality of new tests and corrects small things",
        custom=("run_playwright",),
        skills=("api-steps-catalog", "bdd-style-guide"),
    ),
]
_PIPELINE = "bdd-test-writer"
_ABOUT = "Plans tests, writes them in Gherkin, and reviews them"
_NEXT = "{input}\n\n# Result of the step before, approved by a person\n\n{previous}"
_STEPS = [
    ("Plan", "test-planner", "{input}", True),
    ("Write", "bdd-writer", _NEXT, True),
    ("Review", "test-reviewer", _NEXT, True),
]


async def seed(session: AsyncSession) -> list[str]:
    """Returns what was done, in words."""
    seeder = _Seeder(session)
    prompts = {agent.name: await seeder.prompt(agent.name) for agent in _AGENTS}
    skills = {
        name: await seeder.skill(name) for name in sorted({s for agent in _AGENTS for s in agent.skills})
    }
    server = await seeder.server()
    agents: dict[str, UUID] = {}
    for agent in _AGENTS:  # sub-agents come first
        agents[agent.name] = await seeder.agent(agent, prompts, skills, server, agents)
    await seeder.pipeline(agents)
    return seeder.report or ["Nothing to do: everything is there and unchanged"]


class _Seeder:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self.report: list[str] = []

    async def _add(self, what: str, name: str, *rows: Any) -> None:
        self._session.add_all(rows)
        await self._session.flush()
        self.report.append(f"Created {what} {name}")

    def _compare(
        self, what: str, name: str, ours: dict[str, Any], theirs: dict[str, Any], *, show: bool = True
    ) -> None:
        lines = []
        for field, value in ours.items():
            if theirs[field] != value:
                lines += _difference(field, value, theirs[field]) if show else [f"  {field} is different"]
        if lines:
            self.report.append("\n".join([f"{what} {name} was changed here, and stays as it is:", *lines]))

    async def prompt(self, name: str) -> UUID:
        text = _read(SEED / "prompts" / f"{name}.md")
        row = await self._session.scalar(select(models.Prompt).where(models.Prompt.name == name))
        if row is None:
            row = await cam.prompts.create_prompt(self._session, name, text, AUTHOR, "Came with the app")
            self.report.append(f"Created prompt {name}")
            return row.id
        active = (
            await self._session.get(models.PromptVersion, row.active_version_id)
            if row.active_version_id
            else None
        )
        self._compare("Prompt", name, {"text": text}, {"text": active.content if active else ""})
        return row.id

    async def skill(self, name: str) -> UUID:
        head, _, content = _read(SEED / "skills" / f"{name}.md").removeprefix("---\n").partition("\n---\n")
        ours = {"description": head.removeprefix("description: "), "content": content, "files": {}}
        row = await self._session.scalar(select(models.Skill).where(models.Skill.name == name))
        if row is None:
            row = models.Skill(name=name, **ours)
            await self._add("skill", name, row)
        else:
            self._compare("Skill", name, ours, {field: getattr(row, field) for field in ours})
        return row.id

    async def server(self) -> UUID:
        command, args = mcp_wrapper.wrap("playwright-mcp", MCP_ARGS, [])
        ours = {"type": "local", "command": command, "args": args, "env": {}, "enabled": True}
        row = await self._session.scalar(select(models.McpServer).where(models.McpServer.name == SERVER))
        if row is None:
            about = "A browser for agents, signed in as the test user"
            row = models.McpServer(name=SERVER, description=about, **ours)
            await self._add("MCP server", SERVER, row)
        else:
            # Without the values, which could be private.
            theirs = {field: getattr(row, field) for field in ours}
            self._compare("MCP server", SERVER, ours, theirs, show=False)
        return row.id

    async def agent(
        self,
        agent: _Agent,
        prompts: dict[str, UUID],
        skills: dict[str, UUID],
        server: UUID,
        agents: dict[str, UUID],
    ) -> UUID:
        tools: list[tuple[str, UUID | None, str]] = [("builtin", None, name) for name in agent.builtin]
        tools += [("custom", None, name) for name in agent.custom]
        tools += [("mcp", server, name) for name in MCP_TOOLS] if agent.browser else []
        model = models.Agent
        row = await self._session.scalar(
            select(model)
            .where(model.name == agent.name)
            .options(
                selectinload(model.tools), selectinload(model.skills), selectinload(model.subagent_links)
            )
        )
        if row is None:
            row = model(name=agent.name, description=agent.description, prompt_id=prompts[agent.name])
            await self._add("agent", agent.name, row)
            self._session.add_all(
                [
                    *(
                        models.AgentTool(agent_id=row.id, kind=kind, mcp_server_id=id, tool_name=name)
                        for kind, id, name in tools
                    ),
                    *(models.AgentSkill(agent_id=row.id, skill_id=skills[name]) for name in agent.skills),
                    *(
                        models.AgentSubagent(
                            parent_agent_id=row.id, child_agent_id=agents[name], position=number
                        )
                        for number, name in enumerate(agent.subagents, start=1)
                    ),
                ]
            )
            await self._session.flush()
            return row.id
        ours = {
            "description": agent.description,
            "prompt": prompts[agent.name],
            "prompt version": None,
            "model": None,
            "thinking effort": None,
            "switched on": True,
            "works without being asked": True,
            "tools": _names(f"{kind} {name}" for kind, _, name in tools),
            "skills": _names(agent.skills),
            "sub-agents": [str(agents[name]) for name in agent.subagents],
        }
        theirs = {
            "description": row.description,
            "prompt": row.prompt_id,
            "prompt version": row.pinned_prompt_version_id,
            "model": row.model,
            "thinking effort": row.reasoning_effort,
            "switched on": row.enabled,
            "works without being asked": row.infer,
            "tools": _names(f"{t.kind} {t.tool_name}" for t in row.tools),
            "skills": _names(skill.name for skill in row.skills),
            "sub-agents": [str(link.child_agent_id) for link in row.subagent_links],
        }
        self._compare("Agent", agent.name, ours, theirs)
        return row.id

    async def pipeline(self, agents: dict[str, UUID]) -> None:
        model = models.Pipeline
        row = await self._session.scalar(
            select(model).where(model.name == _PIPELINE).options(selectinload(model.steps))
        )
        steps = [(name, agents[agent], template, gate) for name, agent, template, gate in _STEPS]
        if row is None:
            row = model(name=_PIPELINE, description=_ABOUT)
            await self._add("pipeline", _PIPELINE, row)
            self._session.add_all(
                models.PipelineStep(
                    pipeline_id=row.id,
                    position=number,
                    name=name,
                    agent_id=agent_id,
                    input_template=template,
                    requires_approval=gate,
                )
                for number, (name, agent_id, template, gate) in enumerate(steps, start=1)
            )
            await self._session.flush()
            return
        theirs = [(s.name, s.agent_id, s.input_template, s.requires_approval) for s in row.steps]
        self._compare("Pipeline", _PIPELINE, {"steps": steps}, {"steps": theirs}, show=False)


def _names(names: Iterable[str]) -> str:
    return "\n".join(sorted(names))


def _read(file: Path) -> str:
    return file.read_text("utf-8").strip() + "\n"


def _difference(field: str, ours: Any, theirs: Any) -> list[str]:
    if isinstance(ours, str) and isinstance(theirs, str) and "\n" in ours + theirs:
        changes = difflib.unified_diff(ours.splitlines(), theirs.splitlines(), n=0, lineterm="")
        return [f"  {field}:", *(f"    {line}" for line in list(changes)[2:] if not line.startswith("@@"))]
    return [f"  {field}: {theirs!r} instead of {ours!r}"]


async def main() -> None:
    settings = get_settings()
    db = Database(settings.database_url.get_secret_value())
    redis = Redis.from_url(settings.redis_url.get_secret_value(), decode_responses=True)
    try:
        async with db.begin() as session:
            report = await seed(session)
            server = await session.scalar(select(models.McpServer.id).where(models.McpServer.name == SERVER))
            known = await session.scalar(select(models.McpTool.id).where(models.McpTool.server_id == server))
        print("\n".join(f"- {line}" for line in report))
        if server and known is None:
            try:
                await discovery.discover(redis, server)
                print("- Asked the MCP server for its tools")
            except AppError as exc:
                print(f"- The tools of the MCP server are not known yet: {exc}.")
                print(f"  Later, open the MCP server {SERVER} and press Discover tools.")
    finally:
        await redis.aclose()
        await db.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.ERROR)
    try:
        asyncio.run(main())
    except (AppError, SettingsError) as exc:
        sys.exit(f"Failed: {exc}")
