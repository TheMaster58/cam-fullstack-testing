"""Rules that are the same for everything admins configure."""

from typing import Any

import pytest

from app.models import Role
from tests.configuration.conftest import Config
from tests.conftest import AddUser

NOBODY = "00000000-0000-0000-0000-000000000000"


async def create(config: Config, area: str) -> tuple[Any, dict[str, Any]]:
    """A new row, and a body that changes it."""
    if area == "prompts":
        return await config.prompt(), {"name": "changed"}
    if area == "skills":
        return await config.skill(), {"name": "changed", "description": "d", "content": "c"}
    if area == "scripts":
        return await config.script(), {"name": "changed", "interpreter": "node", "content": "c"}
    if area == "agents":
        return await config.agent(), {"name": "changed"}
    if area == "mcp-servers":
        return await config.local_server("tools"), {"name": "changed", "type": "http", "url": "https://x/mcp"}
    agent = await config.agent()
    steps = [{"name": "other", "agent_id": agent["id"]}]
    return await config.pipeline(agent), {"name": "changed", "steps": steps}


AREAS = ["prompts", "skills", "scripts", "agents", "mcp-servers", "pipelines"]


@pytest.mark.parametrize("area", AREAS)
async def test_create_read_change_delete(config: Config, area: str) -> None:
    row, change = await create(config, area)
    path = f"/{area}/{row['id']}"
    assert await config.ok("GET", path) == row
    assert [r["id"] for r in await config.ok("GET", f"/{area}")] == [row["id"]]

    changed = await config.put(path, row["updated_at"], change)
    assert changed.status_code == 200, changed.text
    assert changed.json()["name"] == "changed"
    assert await config.ok("GET", path) == changed.json()

    await config.ok("DELETE", path)
    assert await config.ok("GET", f"/{area}") == []
    for method in ("GET", "DELETE"):
        await config.refused(method, path, None, 404)
    assert (await config.put(path, row["updated_at"], change)).status_code == 404


@pytest.mark.parametrize("area", AREAS)
async def test_a_change_based_on_an_old_version_is_refused(config: Config, area: str) -> None:
    row, change = await create(config, area)
    path = f"/{area}/{row['id']}"
    first = await config.put(path, row["updated_at"], change)
    second = await config.put(path, row["updated_at"], change)
    assert (second.status_code, second.json()["error"]["code"]) == (409, "changed")
    assert await config.ok("GET", path) == first.json()
    # Saving again without a real change also counts, because others may have looked at it in between.
    assert (await config.put(path, first.json()["updated_at"], change)).status_code == 200

    missing = await config.put(path, None, change)
    assert (missing.status_code, "If-Match" in missing.json()["error"]["message"]) == (422, True)
    assert (await config.put(path, "yesterday", change)).status_code == 422


@pytest.mark.parametrize("area", AREAS)
async def test_names_are_unique(config: Config, area: str) -> None:
    row, change = await create(config, area)
    again = {**change, "name": row["name"]} | ({"content": "x"} if area == "prompts" else {})
    message = await config.refused("POST", f"/{area}", again, 409)
    assert row["name"] in message and "already exists" in message
    other = await config.ok("POST", f"/{area}", {**again, "name": "other"})
    renamed = await config.put(f"/{area}/{other['id']}", other["updated_at"], {**change, "name": row["name"]})
    assert (renamed.status_code, renamed.json()["error"]["code"]) == (409, "already_exists")
    await config.refused("POST", f"/{area}", {**again, "name": "../Bad name"}, 422)


@pytest.mark.parametrize("area", AREAS)
@pytest.mark.parametrize("role", [Role.viewer, Role.qa])
async def test_others_only_read(config: Config, user: AddUser, area: str, role: Role) -> None:
    row, change = await create(config, area)
    other = Config(await user(role))
    path = f"/{area}/{row['id']}"
    assert (await other.ok("GET", path))["name"] == row["name"]
    assert len(await other.ok("GET", f"/{area}")) == 1
    assert (await other.put(path, row["updated_at"], change)).status_code == 403
    await other.refused("POST", f"/{area}", change, 403)
    await other.refused("DELETE", path, None, 403)
    if area == "prompts":
        await other.refused("POST", f"{path}/versions", {"content": "x"}, 403)
        await other.refused("POST", f"{path}/versions/{NOBODY}/activate", None, 403)
    if area == "mcp-servers":
        await other.refused("POST", f"{path}/discover", None, 403)


async def test_things_in_use_are_kept(config: Config) -> None:
    prompt, skill, script = await config.prompt(), await config.skill(), await config.script()
    server = await config.local_server("tools")
    helper = await config.agent("helper")
    writer = await config.agent(
        prompt_id=prompt["id"],
        skill_ids=[skill["id"]],
        script_ids=[script["id"]],
        subagent_ids=[helper["id"]],
        tools=[{"kind": "mcp", "mcp_server_id": server["id"], "name": "*"}],
    )
    pipeline = await config.pipeline(writer)
    for path in (
        f"/prompts/{prompt['id']}",
        f"/skills/{skill['id']}",
        f"/scripts/{script['id']}",
        f"/mcp-servers/{server['id']}",
        f"/agents/{helper['id']}",
    ):
        assert "the agent writer" in await config.refused("DELETE", path, None, 409)
    message = await config.refused("DELETE", f"/agents/{writer['id']}", None, 409)
    assert "the pipeline tests" in message

    await config.ok("DELETE", f"/pipelines/{pipeline['id']}")
    await config.ok("DELETE", f"/agents/{writer['id']}")  # with its links
    await config.ok("DELETE", f"/skills/{skill['id']}")
