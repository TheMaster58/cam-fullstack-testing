"""Who changed what."""

from __future__ import annotations

import importlib
import inspect
import pkgutil

from fastapi.routing import APIRoute

from app import routers
from app.models import Role
from tests.conftest import AddUser
from tests.setup.conftest import Setup, setup

__all__ = ["setup"]
# Changes that are not configuration. Runs and steps themselves say who started and reviewed them.
NOT_CONFIGURATION = {
    "/auth/logout",
    "/notifications/read",
    "/suites/{suite_id}/runs",
    "/suites/{suite_id}/generate",
    "/runs/{run_id}/cancel",
    "/services/{service_id}/environments/{environment_id}/test",
    "/mcp-servers/{server_id}/discover",
    "/api/webhooks/gitlab",
}


async def log(setup: Setup) -> list[tuple[str, ...]]:
    entries = await setup.ok("GET", "/audit-log")
    return [tuple(e[k] for k in ("user", "action", "kind", "name", "details")) for e in entries]


async def test_configuration_and_secrets(setup: Setup) -> None:
    environment, product = await setup.environment(), await setup.product()
    service = await setup.service(product)
    await setup.secret("ORDERS_SECRET", "hunter2-hunter2")
    await setup.secret("ORDERS_SECRET", "hunter3-hunter3")
    settings = {"base_url": "https://x.example", "auth_type": "static_bearer", "auth_secret": "ORDERS_SECRET"}
    await setup.ok("PUT", setup.cell(service, environment), settings)
    await setup.ok("DELETE", f"/services/{service['id']}")
    await setup.ok("DELETE", "/secrets/ORDERS_SECRET")
    assert await log(setup) == [
        ("admin-user", "deleted", "secret", "ORDERS_SECRET", ""),
        ("admin-user", "deleted", "service", "orders/orders-api", ""),
        ("admin-user", "changed", "service", "orders/orders-api", "in qa"),
        ("admin-user", "changed", "secret", "ORDERS_SECRET", ""),
        ("admin-user", "created", "secret", "ORDERS_SECRET", ""),
        ("admin-user", "created", "service", "orders/orders-api", ""),
        ("admin-user", "created", "product", "orders", ""),
        ("admin-user", "created", "environment", "qa", ""),
    ]
    assert "hunter" not in (await setup.client.get("/api/audit-log")).text


async def test_roles(user: AddUser) -> None:
    admin, _ = Setup(await user(Role.admin, "ada")), await user(Role.viewer, "bob")
    bob = next(u for u in await admin.ok("GET", "/users") if u["login"] == "bob")
    await admin.ok("PUT", f"/users/{bob['id']}/role", {"role": "qa"})
    await admin.ok("PUT", f"/users/{bob['id']}/role", {"role": "qa"})  # not a change
    assert await log(admin) == [("ada", "changed", "role", "bob", "viewer → qa")]


async def test_refused_changes_are_not_recorded(setup: Setup) -> None:
    product = await setup.product()
    await setup.service(product)
    await setup.refused("POST", "/products", {"slug": "orders", "name": "Again"}, 409)
    await setup.refused("DELETE", f"/products/{product['id']}", None, 409)
    assert [entry[1:3] for entry in await log(setup)] == [("created", "service"), ("created", "product")]


async def test_pages(setup: Setup) -> None:
    for number in range(5):
        await setup.environment(f"env{number}")
    first = await setup.ok("GET", "/audit-log?limit=2")
    second = await setup.ok("GET", f"/audit-log?limit=2&before={first[-1]['id']}")
    assert [e["name"] for e in first + second] == ["env4", "env3", "env2", "env1"]


async def test_only_admins_see_it(user: AddUser) -> None:
    assert (await (await user(Role.qa)).get("/api/audit-log")).status_code == 403


def test_no_change_is_forgotten() -> None:
    """Every route that changes something either records it, or is in the list above."""
    checked, forgotten = 0, []
    for module in pkgutil.iter_modules(routers.__path__):
        router = getattr(importlib.import_module(f"app.routers.{module.name}"), "router", None)
        for route in router.routes if router else []:
            if not isinstance(route, APIRoute) or route.methods == {"GET"}:
                continue
            if route.path in NOT_CONFIGURATION or route.path.startswith("/steps/"):
                continue
            checked += 1
            if "record(" not in inspect.getsource(route.endpoint):
                forgotten.append(f"{route.methods} {route.path}")
    assert forgotten == []
    assert checked > 30
