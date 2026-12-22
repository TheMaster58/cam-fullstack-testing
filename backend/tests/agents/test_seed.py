"""The pipeline that comes with the app."""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

import cam
import httpx
import pytest
from cam.testing import FakeRun, FakeSdkClient
from sqlalchemy import select

from app import mcp_wrapper
from app.agent_workspace import briefing
from app.scripts.seed import MCP_ARGS, MCP_TOOLS, SEED, seed
from tests.agents.conftest import Step
from tests.configuration.conftest import Config, config
from tests.execute.conftest import TEMPLATE
from tests.fixtures.sut import Sut

__all__ = ["config"]


async def run_seed(app: Any) -> list[str]:
    async with app.state.db.begin() as session:
        return await seed(session)


async def rows(config: Config, area: str) -> dict[str, Any]:
    return {row["name"]: row for row in await config.ok("GET", f"/{area}")}


async def test_everything_is_created_and_can_run(config: Config, app: Any) -> None:
    report = await run_seed(app)
    assert report and all(line.startswith("Created ") for line in report)
    agents = await rows(config, "agents")
    assert set(agents) == {"test-planner", "bdd-writer", "test-reviewer", "ui-explorer"}
    for row in agents.values():
        agent = await config.ok("GET", f"/agents/{row['id']}")
        assert [i["message"] for i in agent["issues"] if i["severity"] == "error"] == []
        tools = {(t["kind"], t["name"]) for t in agent["tools"]}
        assert ("builtin", "files.read") in tools  # snapshots of pages may be files
        assert not tools & {("builtin", "shell"), ("builtin", "web.fetch")}
        assert not {name for _, name in tools} & {"*", "browser_run_code_unsafe", "browser_evaluate"}
    pipeline = (await rows(config, "pipelines"))["bdd-test-writer"]
    assert [s["agent_name"] for s in pipeline["steps"]] == ["test-planner", "bdd-writer", "test-reviewer"]
    assert all(s["requires_approval"] for s in pipeline["steps"])
    server = (await rows(config, "mcp-servers"))["playwright"]
    assert (server["command"], server["args"]) == ("playwright-mcp", MCP_ARGS)
    async with app.state.db.session() as session:
        stored = await session.get(cam.models.McpServer, UUID(server["id"]))
        assert stored.command == mcp_wrapper.COMMAND  # not with the rights of the worker


async def test_twice_changes_nothing(config: Config, app: Any) -> None:
    await run_seed(app)
    areas = ("agents", "prompts", "skills", "mcp-servers", "pipelines")
    before = {area: await rows(config, area) for area in areas}
    assert await run_seed(app) == ["Nothing to do: everything is there and unchanged"]
    assert {area: await rows(config, area) for area in areas} == before


async def test_what_an_admin_changed_stays(config: Config, app: Any) -> None:
    await run_seed(app)
    prompt = (await rows(config, "prompts"))["bdd-writer"]
    path = f"/prompts/{prompt['id']}"
    text = (await config.ok("GET", path))["versions"][0]["content"]
    await config.client.post(
        f"/api{path}/versions",
        json={"content": text + "\nAlways be polite."},
        headers={"If-Match": prompt["updated_at"]},
    )
    skill = (await rows(config, "skills"))["bdd-style-guide"]
    changed = {k: skill[k] for k in ("name", "description", "content", "files")} | {"content": "Mine."}
    await config.put(f"/skills/{skill['id']}", skill["updated_at"], changed)
    agent = await config.ok("GET", f"/agents/{(await rows(config, 'agents'))['ui-explorer']['id']}")
    body = {k: v for k, v in agent.items() if k not in ("id", "updated_at", "issues")}
    await config.put(f"/agents/{agent['id']}", agent["updated_at"], {**body, "model": "gpt-x", "tools": []})
    pipeline = (await rows(config, "pipelines"))["bdd-test-writer"]
    assert (await config.client.delete(f"/api/pipelines/{pipeline['id']}")).status_code == 204

    report = "\n".join(await run_seed(app))
    assert "Prompt bdd-writer was changed here, and stays as it is" in report
    assert "+Always be polite." in report
    assert "Skill bdd-style-guide was changed" in report
    assert "Agent ui-explorer was changed" in report and "gpt-x" in report and "tools" in report
    assert "Created pipeline bdd-test-writer" in report
    assert "test-planner" not in report
    assert (await config.ok("GET", path))["active_version_id"] != prompt["id"]
    assert (await rows(config, "skills"))["bdd-style-guide"]["content"] == "Mine."
    assert (await rows(config, "agents"))["ui-explorer"]["model"] == "gpt-x"


async def test_values_of_mcp_servers_are_not_printed(config: Config, app: Any) -> None:
    await config.local_server(name="playwright", env={"MODE": "private-value"})
    report = "\n".join(await run_seed(app))
    assert "MCP server playwright was changed" in report and "env" in report
    assert "private-value" not in report


def test_the_catalog_has_every_common_step() -> None:
    catalog = (SEED / "skills/api-steps-catalog.md").read_text("utf-8")
    catalog += (SEED / "skills/playwright-locators.md").read_text("utf-8")
    known = re.sub(r'"[^"]*"|\b\d+\b|\b(GET|POST)\b', "_", catalog)
    for file in sorted((TEMPLATE / "common/steps").glob("*.ts")):
        steps = re.findall(r'(?:Given|When|Then)\(\s*"([^"]+)"', file.read_text("utf-8"))
        assert steps
        for step in steps:
            assert re.sub(r"\{\w+\}", "_", step) in known, f"{step} is missing in the catalog"


def test_the_texts_name_real_tools() -> None:
    texts = "\n".join(f.read_text("utf-8") for f in SEED.rglob("*.md"))
    ours = {t.name for t in cam.registry.list()} | set(MCP_TOOLS)
    named = set(re.findall(r"`((?:browser_|call_|run_)\w+)`", texts))
    assert named and named <= ours


@pytest.mark.browser
async def test_the_seeded_writer_writes_a_passing_feature(
    step: Step, sut: Sut, http: httpx.AsyncClient
) -> None:
    """Everything but Copilot is real. With Copilot: test_live.py"""
    await step.settings({"base_url": f"{sut.url}/api"})
    extras = await step.begin(http=http)
    await run_seed(step.app)
    sdk = FakeSdkClient()
    answers: list[str] = []

    async def writer(run: FakeRun) -> str:
        answers.append(await run.call_tool("call_api", {"service": "orders-api", "path": "/public"}))
        feature = "@api\nFeature: Public\n  Scenario: open to all\n"
        feature += '    When I send a GET request to "/public"\n    Then the response status should be 200\n'
        run.write_file("products/orders/features/api/public.feature", feature)
        answers.append(await run.call_tool("run_playwright", {"project": "api"}))
        return "Done"

    sdk.script(writer)
    state = step.app.state
    async with (
        cam.Runtime(secrets=state.secrets, sdk=sdk) as runtime,
        state.db.session() as session,
    ):
        agent = await session.scalar(select(cam.models.Agent.id).where(cam.models.Agent.name == "bdd-writer"))
        result = await runtime.run_agent(
            session, agent, prompt=briefing(extras) + "\nTest /public", workdir=step.work, extras=extras
        )
    assert answers[0].startswith("HTTP 200") and answers[1].startswith("passed: 1 passed")
    assert "products/orders/features/api/public.feature" in result.changed_files
    assert [a.name for a in sdk.runs[0].spec.subagents] == ["ui-explorer"]
