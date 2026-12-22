from typing import Any
from uuid import uuid4

import cam
import pytest
from cam.testing import FakeRun, FakeSdkClient

from tests.configuration.conftest import Config


def messages(agent: Any) -> str:
    return " | ".join(i["message"] for i in agent["issues"])


async def test_saving_replaces_everything_the_agent_uses(config: Config) -> None:
    prompt = await config.prompt()
    skills = [await config.skill(n) for n in ("a-skill", "b-skill")]
    script, server = await config.script(), await config.local_server("tools")
    helpers = [await config.agent(n) for n in ("helper-a", "helper-b")]
    body = {
        "name": "writer",
        "display_name": "Writer",
        "description": "Writes tests",
        "model": "claude-sonnet-5.6",
        "reasoning_effort": "high",
        "prompt_id": prompt["id"],
        "skill_ids": [s["id"] for s in skills],
        "script_ids": [script["id"]],
        "subagent_ids": [helpers[1]["id"], helpers[0]["id"]],  # their order matters
        "tools": [
            {"kind": "builtin", "name": "files.read"},
            {"kind": "mcp", "mcp_server_id": server["id"], "name": "*"},
        ],
    }
    agent = await config.ok("POST", "/agents", body)
    for key in ("display_name", "model", "prompt_id", "script_ids", "subagent_ids"):
        assert agent[key] == body[key]
    assert sorted(agent["skill_ids"]) == sorted(body["skill_ids"])
    assert [(t["kind"], t["name"]) for t in agent["tools"]] == [("builtin", "files.read"), ("mcp", "*")]

    smaller = {
        "name": "writer",
        "skill_ids": [skills[0]["id"]],
        "subagent_ids": [h["id"] for h in helpers],
        "tools": [{"kind": "builtin", "name": "files.read"}],
    }
    changed = (await config.put(f"/agents/{agent['id']}", agent["updated_at"], smaller)).json()
    assert changed["skill_ids"] == smaller["skill_ids"]
    assert changed["subagent_ids"] == smaller["subagent_ids"]
    assert (changed["script_ids"], changed["prompt_id"], changed["model"]) == ([], None, None)
    assert len(changed["tools"]) == 1


async def test_changing_only_links_makes_a_new_version(config: Config) -> None:
    agent, skill = await config.agent(), await config.skill()
    body = {"name": "writer", "skill_ids": [skill["id"]]}
    changed = (await config.put(f"/agents/{agent['id']}", agent["updated_at"], body)).json()
    assert changed["updated_at"] != agent["updated_at"]


async def test_an_agent_with_problems_can_be_saved(config: Config) -> None:
    agent = await config.agent(tools=[{"kind": "custom", "name": "nope"}])
    assert "has no prompt" in messages(agent)
    assert "Tool 'nope' is not registered" in messages(agent)
    assert {i["severity"] for i in agent["issues"]} == {"error"}

    prompt = await config.prompt()
    body = {"name": "writer", "prompt_id": prompt["id"]}
    fixed = (await config.put(f"/agents/{agent['id']}", agent["updated_at"], body)).json()
    assert fixed["issues"] == []


async def test_references_must_exist(config: Config) -> None:
    agent, nobody = await config.agent(), str(uuid4())
    for field, value in {
        "prompt_id": nobody,
        "pinned_prompt_version_id": nobody,
        "skill_ids": [nobody],
        "script_ids": [nobody],
        "subagent_ids": [nobody],
        "tools": [{"kind": "mcp", "mcp_server_id": nobody, "name": "*"}],
    }.items():
        message = await config.refused("POST", "/agents", {"name": "other", field: value}, 422)
        assert nobody in message
    itself = await config.put(
        f"/agents/{agent['id']}", agent["updated_at"], {"name": "writer", "subagent_ids": [agent["id"]]}
    )
    assert itself.status_code == 422
    assert len(await config.ok("GET", "/agents")) == 1  # nothing was half saved


@pytest.mark.parametrize(
    "tool",
    [
        {"kind": "mcp", "name": "*"},  # which server?
        {"kind": "builtin", "name": "files.read", "mcp_server_id": str(uuid4())},
        {"kind": "magic", "name": "x"},
        {"kind": "custom", "name": ""},
    ],
)
async def test_incomplete_tools(config: Config, tool: Any) -> None:
    await config.refused("POST", "/agents", {"name": "a", "tools": [tool]}, 422)


async def test_the_same_thing_twice_counts_once(config: Config) -> None:
    skill = await config.skill()
    tool = {"kind": "builtin", "name": "files.read"}
    agent = await config.agent(skill_ids=[skill["id"]] * 2, tools=[tool, tool])
    assert (len(agent["skill_ids"]), len(agent["tools"])) == (1, 1)


async def test_tools_to_choose_from(config: Config) -> None:
    tools = await config.ok("GET", "/tools")
    risky = {t["name"]: t["risky"] for t in tools["builtin"]}
    assert risky == {"files.read": False, "files.write": False, "shell": True, "web.fetch": True}
    assert all(t["description"] for t in tools["builtin"])
    assert [t["name"] for t in tools["custom"]] == [t.name for t in cam.registry.list()]


async def test_a_whole_pipeline_is_built_with_the_api_and_runs(
    config: Config, app: Any, tmp_path: Any
) -> None:
    """The planner, writer and reviewer of the design, played by a fake Copilot."""
    style = await config.skill("bdd-style-guide")
    agents = {}
    for name in ("ui-explorer", "test-planner", "bdd-writer", "test-reviewer"):
        prompt = await config.prompt(name, f"You are the {name}.")
        extra = {"subagent_ids": [agents["ui-explorer"]["id"]]} if name == "bdd-writer" else {}
        agents[name] = await config.agent(
            name,
            prompt_id=prompt["id"],
            skill_ids=[style["id"]],
            tools=[{"kind": "builtin", "name": g} for g in ("files.read", "files.write")],
            **extra,
        )
        assert agents[name]["issues"] == []
    steps = [
        {"name": "Plan", "agent_id": agents["test-planner"]["id"]},
        {"name": "Write", "agent_id": agents["bdd-writer"]["id"], "requires_approval": False},
        {"name": "Review", "agent_id": agents["test-reviewer"]["id"]},
    ]
    pipeline = await config.ok("POST", "/pipelines", {"name": "bdd-test-writer", "steps": steps})

    async def write(run: FakeRun) -> str:
        assert [a.name for a in run.spec.subagents] == ["ui-explorer"]
        run.write_file("orders.feature", "Feature: Orders")
        return "Written"

    sdk = FakeSdkClient()
    sdk.script("The plan", write, "Fine")
    async with cam.Runtime(secrets=app.state.secrets, sdk=sdk) as runtime, app.state.db.session() as session:
        first = await runtime.run_pipeline(session, pipeline["id"], input="Orders", workdir=tmp_path)
        assert (first.status, len(first.steps)) == ("paused", 1)
        rest = await runtime.run_pipeline(
            session, pipeline["id"], input="Orders", workdir=tmp_path, start_at=2, previous_output="The plan"
        )
    assert rest.steps[0].changed_files == {"orders.feature": "added"}
    assert "The plan" in sdk.runs[1].prompt
