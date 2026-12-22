from typing import Any

import cam

from tests.setup.conftest import Setup


async def test_values_go_in_but_never_out(setup: Setup, app: Any) -> None:
    await setup.ok("PUT", "/secrets/API_KEY", {"value": "hunter2", "description": "For orders"})
    listed = await setup.client.get("/api/secrets")
    assert "hunter2" not in listed.text
    assert [(s["name"], s["description"], s["used_by"]) for s in listed.json()] == [
        ("API_KEY", "For orders", [])
    ]
    async with app.state.db.session() as session:
        assert await app.state.secrets.get(session, "API_KEY") == "hunter2"

    await setup.ok("PUT", "/secrets/API_KEY", {"value": "hunter3"})
    async with app.state.db.session() as session:
        assert await app.state.secrets.get(session, "API_KEY") == "hunter3"
    await setup.ok("DELETE", "/secrets/API_KEY")
    assert await setup.ok("GET", "/secrets") == []


async def test_bad_names_and_empty_values(setup: Setup) -> None:
    assert "Invalid secret name" in await setup.refused("PUT", "/secrets/a%20b", {"value": "x"}, 422)
    await setup.refused("PUT", "/secrets/OK", {"value": ""}, 422)
    await setup.refused("DELETE", "/secrets/NOPE", None, 404)


async def test_a_secret_in_use_is_kept(setup: Setup, app: Any) -> None:
    qa, service = await setup.environment(), await setup.service(await setup.product())
    for name in ("AS_AUTH", "IN_ENV", "IN_MCP"):
        await setup.secret(name)
    await setup.ok(
        "PUT",
        setup.cell(service, qa),
        {
            "base_url": "https://orders.qa",
            "auth_type": "static_bearer",
            "auth_secret": "AS_AUTH",
            "env": {"UI_PASSWORD": "${secret:IN_ENV}"},
        },
    )
    async with app.state.db.begin() as session:
        headers = {"Authorization": "Bearer ${secret:IN_MCP}"}
        session.add(cam.models.McpServer(name="jira", type="http", url="https://jira", headers=headers))
    expected = {
        "AS_AUTH": ["orders/orders-api in qa"],
        "IN_ENV": ["orders/orders-api in qa"],
        "IN_MCP": ["MCP server jira"],
    }
    assert {s["name"]: s["used_by"] for s in await setup.ok("GET", "/secrets")} == expected
    for name, users in expected.items():
        assert users[0] in await setup.refused("DELETE", f"/secrets/{name}", None, 409)
