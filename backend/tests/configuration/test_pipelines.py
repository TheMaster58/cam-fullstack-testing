from typing import Any
from uuid import UUID, uuid4

import pytest

from app.models import JobKind, Run, RunStatus
from tests.configuration.conftest import Config


async def test_steps_are_numbered_and_need_approval_by_default(config: Config) -> None:
    a, b = await config.agent("planner"), await config.agent("writer")
    steps = [
        {"name": "Plan", "agent_id": a["id"]},
        {
            "name": "Write",
            "agent_id": b["id"],
            "requires_approval": False,
            "input_template": '{"x": {input}}',
        },
    ]
    pipeline = await config.ok("POST", "/pipelines", {"name": "tests", "steps": steps})
    seen = [(s["position"], s["name"], s["agent_name"], s["requires_approval"]) for s in pipeline["steps"]]
    assert seen == [(1, "Plan", "planner", True), (2, "Write", "writer", False)]
    assert "{previous}" in pipeline["steps"][0]["input_template"]
    assert pipeline["steps"][1]["input_template"] == '{"x": {input}}'

    body = {"name": "tests", "steps": steps[::-1]}
    changed = (await config.put(f"/pipelines/{pipeline['id']}", pipeline["updated_at"], body)).json()
    assert [(s["position"], s["name"]) for s in changed["steps"]] == [(1, "Write"), (2, "Plan")]
    assert changed["updated_at"] != pipeline["updated_at"]


async def test_bad_steps(config: Config) -> None:
    nobody = str(uuid4())
    steps = [{"name": "x", "agent_id": nobody}]
    assert nobody in await config.refused("POST", "/pipelines", {"name": "p", "steps": steps}, 422)
    await config.refused("POST", "/pipelines", {"name": "p", "steps": []}, 422)


@pytest.mark.parametrize("status", list(RunStatus))
async def test_no_changes_while_it_runs(config: Config, app: Any, status: RunStatus) -> None:
    pipeline = await config.pipeline(await config.agent())
    async with app.state.db.begin() as session:
        run = Run(kind=JobKind.generate, status=status, pipeline_id=UUID(pipeline["id"]))
        session.add(run)
    path = f"/pipelines/{pipeline['id']}"
    steps = [{"name": "x", "agent_id": pipeline["steps"][0]["agent_id"]}]
    changed = await config.put(path, pipeline["updated_at"], {"name": "tests", "steps": steps})
    if status.active:
        assert (changed.status_code, changed.json()["error"]["code"]) == (409, "run_active")
        assert f"#{run.id}" in changed.json()["error"]["message"]
        await config.refused("DELETE", path, None, 409)
        assert await config.ok("GET", path) == pipeline
    else:
        assert changed.status_code == 200
        await config.ok("DELETE", path)
        async with app.state.db.session() as session:
            assert (await session.get(Run, run.id)).pipeline_id is None  # the run itself is kept
