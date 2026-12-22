"""Environments, products and services."""

import pytest

from app.models import Role
from tests.conftest import AddUser
from tests.setup.conftest import Setup


async def test_environments_in_order(setup: Setup) -> None:
    dev, qa = await setup.environment("dev", color="teal"), await setup.environment("qa")
    prod = await setup.environment("prod", is_production=True)
    assert (dev["color"], dev["is_production"], prod["is_production"]) == ("teal", False, True)
    assert [e["slug"] for e in await setup.ok("GET", "/environments")] == ["dev", "qa", "prod"]

    await setup.ok("PUT", "/environments/order", {"ids": [prod["id"], dev["id"], qa["id"]]})
    assert [e["slug"] for e in await setup.ok("GET", "/environments")] == ["prod", "dev", "qa"]
    await setup.refused("PUT", "/environments/order", {"ids": [prod["id"], dev["id"]]}, 409)
    await setup.refused("PUT", "/environments/order", {"ids": [prod["id"]] * 3}, 409)


async def test_change_an_environment(setup: Setup) -> None:
    qa = await setup.environment()
    body = {"name": "Quality", "is_production": True, "color": "red"}
    changed = await setup.ok("PUT", f"/environments/{qa['id']}", body)
    assert (changed["name"], changed["is_production"], changed["slug"]) == ("Quality", True, "qa")
    await setup.refused("PUT", f"/environments/{qa['id']}", {**body, "slug": "other"}, 422)


@pytest.mark.parametrize("slug", ["", "QA", "1qa", "-qa", "q a", "../qa", "q" * 64, "qa\n"])
async def test_slugs_are_folder_names(setup: Setup, slug: str) -> None:
    for path in ("/environments", "/products"):
        await setup.refused("POST", path, {"slug": slug, "name": "x"}, 422)


async def test_names_are_unique(setup: Setup) -> None:
    await setup.environment("qa")
    product, other = await setup.product("orders"), await setup.product("shop")
    await setup.service(product, "web")
    await setup.service(other, "web")  # only unique within a product
    taken = {
        "/environments": {"slug": "qa", "name": "x"},
        "/products": {"slug": "orders", "name": "x"},
        f"/products/{product['id']}/services": {"name": "web", "kind": "web"},
    }
    for path, body in taken.items():
        assert "already exists" in await setup.refused("POST", path, body, 409)


async def test_things_in_use_cannot_be_deleted(setup: Setup) -> None:
    qa, product = await setup.environment(), await setup.product()
    service = await setup.service(product)
    await setup.ok("PUT", setup.cell(service, qa), {"base_url": "https://orders.qa"})
    assert "orders/orders-api" in await setup.refused("DELETE", f"/environments/{qa['id']}", None, 409)
    assert "orders-api" in await setup.refused("DELETE", f"/products/{product['id']}", None, 409)
    await setup.ok("DELETE", f"/services/{service['id']}")  # takes its settings with it
    await setup.ok("DELETE", f"/environments/{qa['id']}")
    await setup.ok("DELETE", f"/products/{product['id']}")
    assert await setup.ok("GET", "/products") == []


async def test_products(setup: Setup) -> None:
    product = await setup.product()
    body = {"name": "Orders 2", "description": "All about orders"}
    await setup.ok("PUT", f"/products/{product['id']}", body)
    assert (await setup.ok("GET", f"/products/{product['id']}"))["description"] == "All about orders"
    await setup.refused("GET", "/products/00000000-0000-0000-0000-000000000000", None, 404)


async def test_only_admins_change_things(setup: Setup, user: AddUser) -> None:
    qa, product = await setup.environment(), await setup.product()
    service = await setup.service(product)
    client = await user(Role.qa)
    for path in ("/environments", "/products", f"/products/{product['id']}/services"):
        assert (await client.get(f"/api{path}")).status_code == 200
    for method, path in [
        ("POST", "/environments"),
        ("PUT", "/environments/order"),
        ("PUT", f"/environments/{qa['id']}"),
        ("DELETE", f"/environments/{qa['id']}"),
        ("POST", "/products"),
        ("PUT", f"/products/{product['id']}"),
        ("DELETE", f"/products/{product['id']}"),
        ("POST", f"/products/{product['id']}/services"),
        ("DELETE", f"/services/{service['id']}"),
        ("PUT", setup.cell(service, qa)),
        ("DELETE", setup.cell(service, qa)),
        ("POST", setup.cell(service, qa) + "/test"),
        ("GET", "/secrets"),
        ("PUT", "/secrets/X"),
        ("DELETE", "/secrets/X"),
    ]:
        assert (await client.request(method, f"/api{path}")).status_code == 403, f"{method} {path}"
