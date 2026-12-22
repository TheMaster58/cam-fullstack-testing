"""The seeded agent with the real Copilot: uv run pytest -m live

It uses the login of the Copilot CLI and costs a few requests. The agent has no browser here, because
Playwright MCP is only installed in the worker's image.
"""

from __future__ import annotations

import asyncio

import cam
import httpx
import pytest
from sqlalchemy import select

from app.agent_workspace import briefing
from app.scripts.seed import seed
from app.tokens import Tokens
from tests.agents.conftest import Step
from tests.configuration.conftest import wrapper_on_path
from tests.conftest import Serve
from tests.fixtures.sut import Sut

__all__ = ["wrapper_on_path"]

TASK = """
Test the API orders-api. This is the approved plan, with two scenarios in one feature:
1. GET /public answers 200, also without a token.
2. POST /orders with {"sku": "ABC-1", "quantity": 0} is refused, because an order needs at least one piece.
   Find out how exactly the API refuses it.
"""


@pytest.mark.live
async def test_the_writer_writes_a_passing_feature(
    step: Step, sut: Sut, serve: Serve, wrapper_on_path: None
) -> None:
    await step.secret(value="sut-secret")
    login = {"token_url": f"{sut.url}/idp/token", "client_id": "cft", "auth_secret": "ORDERS_SECRET"}
    await step.settings({"base_url": f"{sut.url}/api", "auth_type": "client_credentials", **login})
    state = step.app.state
    events: list[cam.Event] = []

    async def note(event: cam.Event) -> None:
        events.append(event)

    async with serve() as url, httpx.AsyncClient() as http:
        state.tokens = Tokens(state.db, state.redis, state.secrets, state.cipher, http)
        settings = state.settings.model_copy(update={"internal_api_url": url})
        extras = await step.begin(settings=settings, http=http, tokens=state.tokens)
        async with state.db.begin() as session:
            await seed(session)
        async with (
            asyncio.timeout(420),
            cam.Runtime(secrets=state.secrets) as runtime,
            state.db.session() as session,
        ):
            agent = await session.scalar(
                select(cam.models.Agent.id).where(cam.models.Agent.name == "bdd-writer")
            )
            prompt = briefing(extras) + "\n# Your task\n" + TASK
            result = await runtime.run_agent(
                session, agent, prompt=prompt, workdir=step.work, extras=extras, on_event=note
            )
        used = [e.data.get("tool") for e in events if e.type == "tool.start"]
        print(result.output, used, result.changed_files, sep="\n\n")
        answer = await step.call("run_playwright", project="api")
    assert answer.startswith("passed: ") and "failed" not in answer
    features = list((step.work / "products/orders/features").rglob("*.feature"))
    text = "\n".join(file.read_text("utf-8") for file in features)
    assert "/public" in text and "VALIDATION_ERROR" in text and "@api" in text
    assert {"call_api", "run_playwright"} <= set(used)
    changed = [path for path in result.changed_files if not path.startswith("products/orders/")]
    assert changed == []
    assert sut.token not in result.output + str([e.data for e in events])
