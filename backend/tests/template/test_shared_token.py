"""The whole way: Playwright -> our API -> Redis -> login server."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
import uvicorn

from app.models import AuthType, Environment, Product, Service, ServiceEnvironment, ServiceKind
from app.tokens import Tokens
from tests.fixtures.sut import Sut
from tests.template.conftest import Project

pytestmark = pytest.mark.browser


async def test_two_runs_share_one_token(app: Any, project: Project, sut: Sut) -> None:
    state = app.state
    async with state.db.begin() as session:
        await state.secrets.set(session, "ORDERS", "sut-secret")
        product = Product(slug="orders", name="Orders")
        qa = Environment(slug="qa", name="QA", sort_order=1)
        session.add_all([product, qa])
        await session.flush()
        service = Service(product_id=product.id, name="orders-api", kind=ServiceKind.api)
        session.add(service)
        await session.flush()
        session.add(
            ServiceEnvironment(
                service_id=service.id,
                environment_id=qa.id,
                base_url=f"{sut.url}/api",
                auth_type=AuthType.client_credentials,
                token_url=f"{sut.url}/idp/token",
                client_id="cft",
                auth_secret="ORDERS",
            )
        )
    project.connect(sut)
    project.feature("""
        Scenario Outline: read <n>
          Given I am authenticated to "orders-api"
          When I send a GET request to "/echo"
          Then the response status should be 200
          Examples:
            | n |
            | 1 |
            | 2 |
            | 3 |
            | 4 |
    """)
    server = uvicorn.Server(uvicorn.Config(app, port=0, lifespan="off", log_level="warning"))
    serving = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110
        await asyncio.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    async with httpx.AsyncClient() as http:
        state.tokens = Tokens(state.db, state.redis, state.secrets, state.cipher, http)
        try:
            for run_id in (1, 2):
                key = await state.run_keys.create(run_id, product.id, qa.id, ttl_s=60)
                project.env |= {
                    "CFT_API_URL": f"http://127.0.0.1:{port}",
                    "CFT_RUN_ID": str(run_id),
                    "CFT_RUN_KEY": key,
                }
                result = await asyncio.to_thread(project.run, "--workers=4")
                assert result.code == 0, result.log
        finally:
            server.should_exit = True
            await serving
    assert sut.idp_requests == 1
