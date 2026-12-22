"""The tool with which agents run their tests, and the browser session that is prepared for them."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from app.agent_workspace import briefing
from app.errors import AppError
from tests.agents.conftest import Step
from tests.conftest import Serve
from tests.fixtures.sut import PASSWORD, Sut

FEATURE = "products/orders/features/api/orders.feature"
LOGIN = """
import type { Page } from "@playwright/test";
export async function login(page: Page, { user, password }: { user: string; password: string }) {
  await page.goto("/login");
  await page.getByLabel("User").fill(user);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("heading", { name: "Welcome ada" }).waitFor({ timeout: 3000 });
}
"""


def feature(*scenarios: str, tags: str = "@api") -> str:
    return f"{tags}\nFeature: Orders\n" + "\n".join(f"  Scenario: {s}" for s in scenarios) + "\n"


GOOD = 'good\n    When I send a GET request to "/public"\n    Then the response status should be 200'
BAD = 'bad\n    When I send a GET request to "/public"\n    Then the response status should be 201'
LEAK = """leak
    Given I am authenticated to "orders-api"
    When I send a GET request to "/leak"
    Then the response status should be 200"""


def summary(step: Step) -> Any:
    return json.loads((step.output / "playwright-summary.json").read_text("utf-8"))


async def with_login(step: Step, sut: Sut) -> None:
    await step.secret("UI_PW", PASSWORD)
    web = await step.service(step.product_row, "shop", "web")
    env = {"UI_USER": "ada", "UI_PASSWORD": "${secret:UI_PW}"}
    await step.settings({"base_url": sut.url, "auth_type": "ui_login", "env": env}, service=web)


@pytest.mark.browser
async def test_passes_fails_and_filters(step: Step, sut: Sut, serve: Serve) -> None:
    await step.secret(value="sut-secret")
    login = {
        "auth_type": "client_credentials",
        "token_url": f"{sut.url}/idp/token",
        "client_id": "cft",
        "auth_secret": "ORDERS_SECRET",
    }
    await step.settings({"base_url": f"{sut.url}/api", **login})
    async with serve() as url:
        import httpx

        from app.tokens import Tokens

        state = step.app.state
        async with httpx.AsyncClient() as http:
            state.tokens = Tokens(state.db, state.redis, state.secrets, state.cipher, http)
            settings = state.settings.model_copy(update={"internal_api_url": url})
            await step.begin(settings=settings, http=http, tokens=state.tokens)
            step.write(FEATURE, feature(GOOD))
            answer = await step.call("run_playwright", project="api")
            assert answer.startswith("passed: 1 passed")
            assert summary(step)["totals"]["passed"] == 1

            step.write("products/orders/features/api/more.feature", feature(BAD, LEAK))
            answer = await step.call("run_playwright")
            assert answer.startswith("failed: 1 passed, 2 failed")
            assert "bad" in answer and "Then the response status should be 201" in answer
            assert "expected status 201, got 200" in answer
            assert sut.token not in answer and "***" in answer
            saved = summary(step)
            assert saved["status"] == "failed" and len(saved["failures"]) == 2
            assert sut.token not in json.dumps(saved)
            assert ("tests.end", {"status": "failed", "totals": saved["totals"]}) in step.emitted

            answer = await step.call("run_playwright", project="api", feature_paths=[FEATURE])
            assert answer.startswith("passed: 1 passed")
            assert (await step.call("run_playwright", grep="bad")).startswith("failed: 1 failed")
            assert "No scenario" in await step.call("run_playwright", project="ui")
            # The key for tokens ends with the tests.
            assert await state.redis.exists("run-key:7") == 0
    left = {p.name for p in step.extras["private_dir"].iterdir()}
    assert left == {"state.json"}
    assert not (step.work / "node_modules").exists()


@pytest.mark.browser
async def test_tests_that_cannot_run(step: Step, sut: Sut) -> None:
    await step.settings({"base_url": f"{sut.url}/api"})
    await step.begin()
    assert "products/orders/features" in await step.call("run_playwright")
    step.write(FEATURE, "@api\nFeature: x\n  Scenario: y\n    Given a\n    Whenever b\n")
    answer = await step.call("run_playwright")
    assert answer.startswith("error: ") and "orders.feature" in answer and "Whenever" in answer
    step.write(FEATURE, feature("z\n    Given nobody wrote this step"))
    answer = await step.call("run_playwright")
    assert answer.startswith("error: ") and "nobody wrote this step" in answer
    assert summary(step)["status"] == "error"


@pytest.mark.parametrize(
    "path",
    ["--config=evil.ts", "../x.feature", "products/other/features/a.feature", "/etc/passwd",
     "products/orders/features/../steps/a.ts", "products/orders/features/none.feature"],
)  # fmt: skip
async def test_only_features_of_the_product(step: Step, path: str) -> None:
    await step.begin()
    step.write(FEATURE, feature(GOOD))
    answer = await step.call("run_playwright", feature_paths=[path])
    assert answer.startswith("ToolError: ") and path in answer


@pytest.mark.browser
async def test_cancelling_stops_the_tests(step: Step, sut: Sut) -> None:
    await step.settings({"base_url": f"{sut.url}/api"})
    await step.begin()
    step.write(FEATURE, feature("endless\n    Given it takes forever"))
    code = 'import { Given } from "../../../common/fixtures.ts";\n'
    code += 'Given("it takes forever", async () => { await new Promise((d) => setTimeout(d, 50_000)); });\n'
    step.write("products/orders/steps/slow.steps.ts", code)
    cancel = asyncio.Event()
    asyncio.get_running_loop().call_later(4, cancel.set)
    async with asyncio.timeout(30):
        answer = await step.call("run_playwright", cancel=cancel)
    assert answer.startswith("cancelled")


@pytest.mark.browser
async def test_the_browser_is_signed_in(step: Step, sut: Sut) -> None:
    await with_login(step, sut)
    hi = 'Scenario: hi\n  Given I open "/"\n  Then I should see the heading "Welcome ada"'
    await step.feature(hi, tags="@ui")
    extras = await step.begin()
    state = extras["private_dir"] / "state.json"
    assert json.loads(state.read_text()) == {"cookies": [], "origins": []}
    text = briefing(extras)
    assert "products/orders/login.ts" in text and "write it first" in text
    assert PASSWORD not in text

    # The agent writes it, runs the tests, and can then look at the pages behind the login.
    step.write(
        "products/orders/login.ts",
        LOGIN.replace("await page.goto", 'throw new Error("no form"); await page.goto'),
    )
    answer = await step.call("run_playwright", project="ui")
    assert answer.startswith("failed") and "login" in answer
    assert "browser_close" not in answer
    step.write("products/orders/login.ts", LOGIN)
    answer = await step.call("run_playwright", project="ui")
    assert answer.startswith("passed") and "browser_close" in answer
    assert [c["name"] for c in json.loads(state.read_text())["cookies"]] == ["session"]
    logins = sut.logins
    assert "browser_close" not in await step.call("run_playwright", project="ui")
    assert sut.logins == logins + 1  # only the tests themselves

    await step.push({"products/orders/login.ts": LOGIN})
    extras = await step.begin()
    assert "signed in" in briefing(extras)
    assert json.loads((extras["private_dir"] / "state.json").read_text())["cookies"]


async def test_the_briefing(step: Step) -> None:
    await step.settings({"base_url": "https://orders.qa/api"})
    await step.service(step.product_row, "billing")
    text = briefing(await step.begin())
    for part in ("products/orders/", "runs/r7/02-bdd-writer", "orders-api", "https://orders.qa/api"):
        assert part in text
    assert "billing is not set up" in text and "login.ts" not in text
    assert (step.work / ".playwright-mcp").is_dir()


async def test_agents_stay_away_from_production(step: Step) -> None:
    await step.ok("PUT", f"/environments/{step.qa['id']}", {"name": "QA", "is_production": True})
    with pytest.raises(AppError, match="production"):
        await step.begin()


def test_the_run_folder_is_separate(tmp_path: Path) -> None:
    """The MCP server is configured with ../private/state.json."""
    from app.scripts.seed import MCP_ARGS

    assert MCP_ARGS[MCP_ARGS.index("--storage-state") + 1] == "../private/state.json"
