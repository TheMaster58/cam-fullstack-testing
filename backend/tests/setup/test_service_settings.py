"""What a service looks like in one environment, and what a test run gets from it."""

from typing import Any
from uuid import UUID

import pytest

from app.environments import resolve_env, resolve_services
from app.errors import AppError
from tests.fake_services import CLIENT_SECRET, TOKEN, FakeServices
from tests.setup.conftest import Setup

LOGIN = {
    "auth_type": "client_credentials",
    "token_url": "https://login.qa/token",
    "client_id": "cft",
    "auth_secret": "ORDERS_SECRET",
}


async def test_save_change_and_remove(setup: Setup) -> None:
    qa, product = await setup.environment(), await setup.product()
    service = await setup.service(product)
    await setup.secret()
    body = {"base_url": "https://orders.qa/v1/", **LOGIN, "scope": "orders.read", "env": {"REGION": "eu"}}
    await setup.ok("PUT", setup.cell(service, qa), body)
    [listed] = await setup.ok("GET", f"/products/{product['id']}/services")
    [settings] = listed["environments"]
    assert settings == {
        **body,
        "environment_id": qa["id"],
        "base_url": "https://orders.qa/v1",  # paths start with a slash
        "token_ttl_override_s": None,
        "enabled": True,
    }
    await setup.ok("PUT", setup.cell(service, qa), {"base_url": "https://other.qa"})
    [listed] = await setup.ok("GET", f"/products/{product['id']}/services")
    assert listed["environments"][0]["auth_type"] == "none"
    await setup.ok("DELETE", setup.cell(service, qa))
    assert (await setup.ok("GET", f"/products/{product['id']}/services"))[0]["environments"] == []


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"base_url": "ftp://orders.qa"}, "base_url"),
        ({"base_url": "https://user:hunter2@orders.qa"}, "base_url"),
        ({"base_url": "https://orders.qa?x=1"}, "base_url"),
        ({"base_url": "https://"}, "base_url"),
        ({"auth_type": "client_credentials"}, "token_url, client_id, auth_secret"),
        ({"auth_type": "static_bearer"}, "auth_secret"),
        ({"auth_type": "ui_login"}, "UI_USER, UI_PASSWORD"),
        ({"auth_type": "static_bearer", "auth_secret": "NOPE"}, "NOPE"),
        ({"env": {"API_KEY": "${secret:NOPE}"}}, "NOPE"),
        ({"env": {"UI_PASSWORD": "hunter2"}}, "UI_PASSWORD"),
        ({"env": {"lower": "x"}}, "lower"),
        ({"env": {"CFT_ENV": "x"}}, "CFT_ENV"),
        ({"env": {"PATH": "x"}}, "PATH"),
        ({"token_ttl_override_s": 0}, "token_ttl_override_s"),
    ],
)
async def test_mistakes_are_explained(setup: Setup, change: dict[str, Any], message: str) -> None:
    qa, service = await setup.environment(), await setup.service(await setup.product())
    body = {"base_url": "https://orders.qa", **change}
    answer = await setup.refused("PUT", setup.cell(service, qa), body, 422)
    assert message in answer and "hunter2" not in answer


async def test_what_a_run_gets(setup: Setup, app: Any) -> None:
    qa, uat, product = await setup.environment(), await setup.environment("uat"), await setup.product()
    api, web = await setup.service(product), await setup.service(product, "web", "web")
    await setup.service(product, "forgotten")
    await setup.secret("QA_PASSWORD", "hunter2")
    env = {"UI_USER": "ada", "UI_PASSWORD": "${secret:QA_PASSWORD}"}
    await setup.ok("PUT", setup.cell(api, qa), {"base_url": "https://orders.qa", "env": {"UI_USER": "ada"}})
    await setup.ok(
        "PUT", setup.cell(web, qa), {"base_url": "https://shop.qa", "auth_type": "ui_login", "env": env}
    )
    await setup.ok("PUT", setup.cell(web, uat), {"base_url": "https://shop.uat", "enabled": False})
    product_id, qa_id, uat_id = UUID(product["id"]), UUID(qa["id"]), UUID(uat["id"])

    async with app.state.db.session() as session:
        found = {s.name: s for s in await resolve_services(session, product_id, qa_id)}
        assert (found["orders-api"].base_url, found["orders-api"].kind) == ("https://orders.qa", "api")
        assert found["forgotten"].problem == "forgotten is not set up for qa"
        assert "hunter2" not in repr(found) and "QA_PASSWORD" not in repr(found)
        # Both services may set the same variable to the same value.
        assert await resolve_env(session, app.state.secrets, product_id, qa_id) == {
            "UI_USER": "ada",
            "UI_PASSWORD": "hunter2",
        }
        with pytest.raises(AppError) as caught:
            await resolve_services(session, product_id, uat_id)
        assert "web is switched off for uat" in caught.value.message
        assert "orders-api is not set up for uat" in caught.value.message


async def test_two_services_disagree_about_a_variable(setup: Setup, app: Any) -> None:
    qa, product = await setup.environment(), await setup.product()
    for name, value in (("a-api", "eu"), ("b-api", "us")):
        service = await setup.service(product, name)
        body = {"base_url": "https://orders.qa", "env": {"REGION": value}}
        await setup.ok("PUT", setup.cell(service, qa), body)
    async with app.state.db.session() as session:
        with pytest.raises(AppError, match=r"REGION.*a-api.*b-api"):
            await resolve_env(session, app.state.secrets, UUID(product["id"]), UUID(qa["id"]))


async def check(setup: Setup, base_url: str, **values: Any) -> Any:
    qa, service = await setup.environment(), await setup.service(await setup.product())
    await setup.ok("PUT", setup.cell(service, qa), {"base_url": base_url, **values})
    return await setup.ok("POST", setup.cell(service, qa) + "/test")


async def test_connection_with_a_token(setup: Setup, services: FakeServices) -> None:
    await setup.secret()
    result = await check(setup, "https://orders.qa", **LOGIN, scope="orders.read")
    assert result == {"ok": True, "message": "Got a token. The service answered with status 200."}
    assert b"scope=orders.read" in services.requests[0].content


@pytest.mark.parametrize(
    ("base_url", "ok", "message"),
    [
        ("https://orders.qa", True, "The service answered with status 401."),  # reachable is all we ask
        ("https://shop.qa", True, "The service answered with status 302."),
        ("https://slow.qa", False, "The service did not answer within 10 seconds."),
        ("https://gone.qa", False, "The service cannot be reached. Check the address and the network."),
        ("https://self-signed.qa", False, "The service's certificate is not trusted."),
    ],
)
async def test_connection_without_login(setup: Setup, base_url: str, ok: bool, message: str) -> None:
    assert await check(setup, base_url) == {"ok": ok, "message": message}


async def test_connection_where_the_service_has_an_error(setup: Setup, services: FakeServices) -> None:
    services.status = 503
    await setup.secret("TOKEN", TOKEN)
    result = await check(setup, "https://orders.qa", auth_type="static_bearer", auth_secret="TOKEN")
    assert result == {"ok": False, "message": "The service answered with status 503."}


async def test_connection_with_a_refused_token(setup: Setup) -> None:
    await setup.secret("TOKEN", "outdated")
    result = await check(setup, "https://orders.qa", auth_type="static_bearer", auth_secret="TOKEN")
    assert result == {"ok": False, "message": "The service refused the token (status 401)."}


@pytest.mark.parametrize(
    ("token_url", "secret", "message"),
    [
        (
            "https://login.qa/token",
            "wrong-secret",
            "No token: the login server said invalid_client",
        ),
        ("https://broken-login.qa", CLIENT_SECRET, "No token: the login server's answer contains none."),
        ("https://gone.qa", CLIENT_SECRET, "No token: the login server cannot be reached."),
    ],
)
async def test_connection_without_a_token(setup: Setup, token_url: str, secret: str, message: str) -> None:
    await setup.secret(value=secret)
    result = await check(setup, "https://orders.qa", **{**LOGIN, "token_url": token_url})
    assert result["ok"] is False
    assert result["message"].startswith(message)
    assert secret not in str(result)
