"""The tool with which agents try out an API."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from tests.agents.conftest import Step

SECRET = "client-secret-7f3a"
PASSWORD = "pass-word-55"


class Orders:
    """https://orders.qa/api, whose token can be refused once, and the login server."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.logins = 0
        self.valid = "token-1"
        self.answers: dict[str, httpx.Response] = {}

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "login.qa":
            self.logins += 1
            return httpx.Response(200, json={"access_token": f"token-{self.logins}", "expires_in": 3600})
        self.requests.append(request)
        assert request.url.host == "orders.qa", "it left the service"
        path = request.url.path.removeprefix("/api")
        if path in self.answers:
            return self.answers[path]
        if path == "/gone":
            raise httpx.ConnectError(f"cannot connect with {SECRET}", request=request)
        if path == "/echo":
            headers = {k: v for k, v in request.headers.items() if k.startswith(("x-", "auth", "content-t"))}
            return httpx.Response(200, json={"headers": headers, "body": request.content.decode()})
        if request.headers.get("Authorization") != f"Bearer {self.valid}":
            return httpx.Response(401, json={"error": "who are you?"})
        return httpx.Response(200, json={"url": str(request.url), "method": request.method})


@pytest.fixture
async def orders(step: Step) -> Any:
    target = Orders()
    await step.secret(value=SECRET)
    await step.secret("UI_PW", PASSWORD)
    await step.settings(
        {
            "base_url": "https://orders.qa/api",
            "auth_type": "client_credentials",
            "token_url": "https://login.qa/token",
            "client_id": "cft",
            "auth_secret": "ORDERS_SECRET",
            "env": {"UI_PASSWORD": "${secret:UI_PW}"},
        }
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(target.handle)) as http:
        state = step.app.state
        from app.tokens import Tokens

        tokens = Tokens(state.db, state.redis, state.secrets, state.cipher, http, refresh_pause_s=0)
        await step.begin(http=http, tokens=tokens)
        yield target


def body(answer: str) -> Any:
    return json.loads(answer.split("\n\n", 1)[1])


async def get(step: Step, path: str, **params: Any) -> str:
    return await step.call("call_api", service="orders-api", path=path, **params)


async def test_it_adds_the_token(step: Step, orders: Orders) -> None:
    answer = await get(step, "/v1/orders", query={"q": "a&b", "n": "1"})
    assert answer.startswith("HTTP 200 OK\n") and "content-type: application/json" in answer
    assert body(answer) == {"url": "https://orders.qa/api/v1/orders?q=a%26b&n=1", "method": "GET"}
    answer = await get(step, "/v1/orders", authenticated=False)
    assert answer.startswith("HTTP 401 ")
    assert orders.logins == 1


async def test_it_sends_json_and_headers(step: Step, orders: Orders) -> None:
    call = {"service": "orders-api", "path": "/echo", "method": "POST", "headers": {"X-Tenant": "t1"}}
    got = body(await step.call("call_api", **call, json_body={"sku": "ä"}))
    assert got["headers"]["x-tenant"] == "t1"
    assert (got["headers"]["content-type"], json.loads(got["body"])) == ("application/json", {"sku": "ä"})
    assert body(await step.call("call_api", **call, json_body=None))["body"] == "null"  # is JSON too
    assert body(await step.call("call_api", **call))["body"] == ""


@pytest.mark.parametrize(
    "path",
    [
        "https://evil.example/x",
        "//evil.example/x",
        "/\\evil.example",
        "\\\\evil.example",
        "@evil.example/",
        "v1/orders",
        "/../admin",
        "/v1/../../admin",
        "/v1/%2e%2e/%2E%2e/admin",
        "/v1/..%2f..%2fadmin",
        "/v1/%252e%252e/%252e%252e/admin",
        "/v1/..;/..;/admin",
        "/./admin",
        "/v1\r\nHost: evil",
        "/v1#x",
        "",
    ],
)
async def test_paths_that_could_leave_the_service(step: Step, orders: Orders, path: str) -> None:
    answer = await get(step, path)
    assert answer.startswith("ToolError: ") and "path" in answer
    assert orders.requests == [] and orders.logins == 0


async def test_a_query_in_the_path_is_fine(step: Step, orders: Orders) -> None:
    answer = await get(step, "/v1?next=//x/../y", query={"b": "2"})
    assert body(answer)["url"] == "https://orders.qa/api/v1?next=%2F%2Fx%2F..%2Fy&b=2"


@pytest.mark.parametrize(
    "location",
    [
        "https://evil.example/x",
        "//evil.example/x",
        "http://orders.qa/api/v1",  # not encrypted
        "https://orders.qa:8443/api/v1",
        "https://orders.qa/admin",  # another application on the same server
        "https://orders.qa/api/../admin",
        "https://user@orders.qa/api/v1",
        "/api/%2e%2e/admin",
    ],
)
async def test_redirects_that_leave_the_service(step: Step, orders: Orders, location: str) -> None:
    orders.answers["/old"] = httpx.Response(302, headers={"Location": location})
    answer = await get(step, "/old")
    assert answer.startswith("ToolError: ") and "redirects" in answer
    assert len(orders.requests) == 1


async def test_redirects_inside_the_service(step: Step, orders: Orders) -> None:
    orders.answers["/old"] = httpx.Response(302, headers={"Location": "/api/new"})
    answer = await get(step, "/old", method="POST", json_body={"a": 1})
    assert body(answer) == {"url": "https://orders.qa/api/new", "method": "GET"}
    orders.answers["/keep"] = httpx.Response(307, headers={"Location": "echo"})
    answer = await get(step, "/keep", method="POST", json_body={"a": 1})
    assert json.loads(body(answer)["body"]) == {"a": 1}
    orders.answers["/loop"] = httpx.Response(302, headers={"Location": "/api/loop"})
    answer = await get(step, "/loop")
    assert "redirects too often" in answer


@pytest.mark.parametrize("name", ["Authorization", "authorization ", "Proxy-Authorization", "HOST", "Cookie"])
async def test_headers_that_agents_cannot_set(step: Step, orders: Orders, name: str) -> None:
    answer = await get(step, "/echo", headers={name: "x"})
    assert answer.startswith("ToolError: ") and name.strip().lower() in answer.lower()
    assert orders.requests == []


async def test_a_refused_token_is_renewed_once(step: Step, orders: Orders) -> None:
    await get(step, "/v1")
    orders.valid = "token-2"
    assert (await get(step, "/v1")).startswith("HTTP 200")
    orders.valid = "never"
    before = len(orders.requests)
    assert (await get(step, "/v1")).startswith("HTTP 401")
    assert len(orders.requests) == before + 2


async def test_nothing_secret_reaches_the_agent(step: Step, orders: Orders) -> None:
    text = f"{SECRET} {PASSWORD} Bearer token-1"
    headers = {"X-Debug": text, "Set-Cookie": "session=abcdef; HttpOnly"}
    orders.answers["/leak"] = httpx.Response(500, text=text, headers=headers)
    answer = await get(step, "/leak")
    assert "*** *** Bearer ***" in answer and "set-cookie: session=***" in answer
    # A secret at the place where the text is cut must not stay in half.
    orders.answers["/long"] = httpx.Response(200, text="x" * 19_990 + "token-1" + "y" * 100)
    answer += await get(step, "/long")
    answer += await get(step, "/gone")
    orders.answers["/headers"] = httpx.Response(200, headers={"X-Long": "x" * 3950 + "token-1" * 20})
    answer += await get(step, "/headers")
    for secret in (SECRET, PASSWORD, "token-1", "token-", "abcdef"):
        assert secret not in answer
    assert "cannot be reached" in answer


async def test_large_and_binary_answers(step: Step, orders: Orders) -> None:
    orders.answers["/big"] = httpx.Response(200, text="ä" * 3_000_000)
    answer = await get(step, "/big")
    assert len(answer.encode()) < 21_000 and "more" in answer.splitlines()[-1]
    orders.answers["/file"] = httpx.Response(
        200, content=b"\x89PNG\x00\xff", headers={"Content-Type": "image/png"}
    )
    assert "(not a text: image/png, 6 bytes)" in await get(step, "/file")
    odd = httpx.Response(
        200, content="grün".encode("latin-1"), headers={"Content-Type": "text/plain; charset=latin-1"}
    )
    orders.answers["/latin"] = odd
    assert "grün" in await get(step, "/latin")
    orders.answers["/none"] = httpx.Response(204)
    assert (await get(step, "/none")).startswith("HTTP 204 No Content")


async def test_services_that_cannot_be_used(step: Step, orders: Orders) -> None:
    answer = await step.call("call_api", service="nope", path="/")
    assert answer.startswith("ToolError: ") and "orders-api" in answer
    await step.service(step.product_row, "billing")
    http = step.extras["kit"].http
    await step.begin(http=http)
    assert "billing is not set up for qa" in await step.call("call_api", service="billing", path="/")


def test_the_parameters_are_described() -> None:
    import cam

    tool = cam.registry.get("call_api")
    schema = tool.json_schema()["properties"]
    assert all("description" in value for value in schema.values()), schema
    with pytest.raises(ValidationError):
        tool.params_model.model_validate({"service": "a", "path": "/", "method": "TRACE"})
