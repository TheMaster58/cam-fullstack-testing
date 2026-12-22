from typing import Any

import httpx
import pytest

from app.models import Role
from tests.conftest import AddUser
from tests.fake_services import CLIENT_SECRET


class Setup:
    """Creates things through the API, as an admin."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def ok(self, method: str, path: str, body: Any = None) -> Any:
        response = await self.client.request(method, f"/api{path}", json=body)
        assert response.status_code < 300, response.text
        return response.json() if response.content else None

    async def refused(self, method: str, path: str, body: Any, status: int) -> str:
        response = await self.client.request(method, f"/api{path}", json=body)
        assert response.status_code == status, response.text
        return response.json()["error"]["message"]  # type: ignore[no-any-return]

    async def environment(self, slug: str = "qa", **values: Any) -> Any:
        return await self.ok("POST", "/environments", {"slug": slug, "name": slug.upper(), **values})

    async def product(self, slug: str = "orders") -> Any:
        return await self.ok("POST", "/products", {"slug": slug, "name": slug.title()})

    async def service(self, product: Any, name: str = "orders-api", kind: str = "api") -> Any:
        return await self.ok("POST", f"/products/{product['id']}/services", {"name": name, "kind": kind})

    async def secret(self, name: str = "ORDERS_SECRET", value: str = CLIENT_SECRET) -> None:
        await self.ok("PUT", f"/secrets/{name}", {"value": value})

    def cell(self, service: Any, environment: Any) -> str:
        return f"/services/{service['id']}/environments/{environment['id']}"


@pytest.fixture
async def setup(user: AddUser) -> Setup:
    return Setup(await user(Role.admin))
