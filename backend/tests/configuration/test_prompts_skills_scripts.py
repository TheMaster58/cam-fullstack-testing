from typing import Any

import pytest

from app.models import Role
from tests.configuration.conftest import Config
from tests.conftest import AddUser


async def test_a_prompt_changes_by_adding_versions(config: Config) -> None:
    prompt = await config.prompt(content="one")
    path = f"/prompts/{prompt['id']}"

    async def add(based_on: Any, **body: Any) -> Any:
        response = await config.client.post(
            f"/api{path}/versions", json=body, headers={"If-Match": based_on["updated_at"]}
        )
        assert response.status_code == 201, response.text
        return response.json()

    second = await add(prompt, content="two", note="Shorter")
    assert [(v["version"], v["content"], v["note"]) for v in second["versions"]] == [
        (2, "two", "Shorter"),
        (1, "one", None),
    ]
    assert second["versions"][0]["created_by"] == "admin-user"
    assert second["active_version_id"] == second["versions"][0]["id"]

    draft = await add(second, content="three", activate=False)
    assert draft["active_version_id"] == second["active_version_id"]

    first = second["versions"][1]["id"]
    back = await config.ok("POST", f"{path}/versions/{first}/activate")
    assert back["active_version_id"] == first
    assert [p["active_version"] for p in await config.ok("GET", "/prompts")] == [1]


async def test_two_people_editing_a_prompt(config: Config) -> None:
    prompt = await config.prompt()
    url, headers = f"/api/prompts/{prompt['id']}/versions", {"If-Match": prompt["updated_at"]}
    assert (await config.client.post(url, json={"content": "a"}, headers=headers)).status_code == 201
    late = await config.client.post(url, json={"content": "b"}, headers=headers)
    assert (late.status_code, late.json()["error"]["code"]) == (409, "changed")


async def test_versions_belong_to_their_prompt(config: Config) -> None:
    mine, other = await config.prompt("mine"), await config.prompt("other")
    foreign = other["versions"][0]["id"]
    await config.refused("POST", f"/prompts/{mine['id']}/versions/{foreign}/activate", None, 404)
    await config.refused("POST", "/prompts", {"name": "empty", "content": " "}, 422)


@pytest.mark.parametrize(
    "path", ["../x.md", "/etc/x", "C:/x", "a/../../x", "SKILL.md", "", "a//b", "a\\..\\b"]
)
async def test_skill_files_stay_in_their_folder(config: Config, path: str) -> None:
    body = {"name": "s", "description": "d", "content": "c", "files": {path: "x"}}
    assert "file" in await config.refused("POST", "/skills", body, 422)


async def test_skill_files(config: Config) -> None:
    files = {"examples/api.feature": "Feature: x", "notes.md": ""}
    assert (await config.skill(files=files))["files"] == files


async def test_only_admins_see_what_a_script_does(config: Config, user: AddUser) -> None:
    script = await config.script(content="print('internal')", timeout_s=5)
    assert (script["content"], script["timeout_s"]) == ("print('internal')", 5)
    qa = await user(Role.qa)
    for path in ("/api/scripts", f"/api/scripts/{script['id']}"):
        response = await qa.get(path)
        assert response.status_code == 200
        assert "internal" not in response.text


@pytest.mark.parametrize("change", [{"interpreter": "perl"}, {"timeout_s": 0}, {"content": ""}])
async def test_bad_scripts(config: Config, change: Any) -> None:
    body = {"name": "s", "interpreter": "bash", "content": "ls", **change}
    await config.refused("POST", "/scripts", body, 422)
