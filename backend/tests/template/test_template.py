"""The Playwright project that the artifacts repository starts with."""

import base64
import io
import re
import subprocess
import zipfile

import pytest

from tests.fixtures.sut import PASSWORD, Sut
from tests.template.conftest import Outcome, Project, npm

pytestmark = pytest.mark.browser

LOGIN = """
    import type { Page } from "@playwright/test";
    export async function login(page: Page, { user, password }: { user: string; password: string }) {
      await page.goto("/login");
      await page.getByLabel("User").fill(user);
      await page.getByLabel("Password").fill(password);
      await page.getByRole("button", { name: "Sign in" }).click();
      await page.getByRole("heading", { name: "Welcome" }).waitFor({ timeout: 2000 });
    }
"""


EMBEDDED_ZIP = re.compile(rb"data:application/zip;base64,([\w+/=]+)")


def everything_written(outcome: Outcome) -> str:
    """The log and every report file. Zip files are unpacked, also the one inside of the HTML report."""
    text = outcome.log
    for file in outcome.output.rglob("*"):
        if not file.is_file():
            continue
        content = file.read_bytes()
        text += content.decode("latin-1")
        zips = [content] if file.suffix == ".zip" else []
        if file.name == "index.html" and file.parent.name == "html":
            zips = [base64.b64decode(part) for part in EMBEDDED_ZIP.findall(content)]
            assert zips, "the HTML report has a new format"
        for data in zips:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                text += "".join(archive.read(name).decode("latin-1") for name in archive.namelist())
    return text


def test_we_would_notice_a_password_in_the_reports(project: Project, sut: Sut) -> None:
    project.connect(sut)
    project.feature("""
        @signed-out
        Scenario: types it in a test
          Given I open "/login"
          When I fill in "Password" with "typed-{word}"
          Then I should see the heading "Goodbye"
    """.replace("{word}", "in-a-test"), tags="@ui")  # fmt: skip
    result = project.run("--project=ui", "--retries=0")
    for file in result.output.glob("*.*"):  # the obvious places do not count
        file.unlink()
    result.log = ""
    assert "typed-in-a-test" in everything_written(result)


def test_the_example_runs_without_any_settings(project: Project) -> None:
    result = project.run()
    assert result.code == 0, result.log
    assert "::cft::" not in result.log  # that is for CAM Fullstack Testing; people get a normal list
    types = subprocess.run([npm("npx"), "tsc", "--noEmit"], cwd=project.path, capture_output=True, text=True)
    assert types.returncode == 0, types.stdout


def test_api_steps_pass(project: Project, sut: Sut) -> None:
    project.connect(sut)
    project.feature("""
        Background:
          Given I am authenticated to "orders-api"

        Scenario: create and reuse
          When I send a POST request to "/orders" with JSON body:
            \"\"\"
            { "sku": "A \\"quoted\\" one", "quantity": 2 }
            \"\"\"
          Then the response status should be 201
          And the response body should contain fields:
            | id | note | items[0].sku |
          And the response field "status" should equal "CREATED"
          And the response field "items[0].quantity" should equal 2
          And the response field "paid" should equal false
          And the response field "note" should equal null
          And the response field "id" should match "^ord/\\d+$"
          When I save the response field "id" as "orderId"
          And I save the response field "number" as "number"
          And I save the response field "items[0].sku" as "sku"
          And I send a PUT request to "/orders/{orderId}" with JSON body:
            \"\"\"
            { "number": {number}, "text": "{number}", "sku": "{sku}" }
            \"\"\"
          Then the response field "path" should equal "/orders/ord%2F7"
          And the response field "method" should equal "PUT"
          And the response field "body.number" should equal 42
          And the response field "body.text" should equal "42"
          And the response field "body.sku" should equal "{sku}"

        Scenario: query and headers
          When I send a GET request to "/echo?a=1" with query:
            | q | red & blue |
          Then the response field "query.q" should equal "red & blue"
          And the response field "query.a" should equal "1"
          When I send a DELETE request to "/echo" with headers:
            | X-Trace | t-1 |
          Then the response field "headers.x-trace" should equal "t-1"
          And the response field "method" should equal "DELETE"

        Scenario: without a token
          Given I am not authenticated
          When I send a GET request to "/orders"
          Then the response status should be 401

        Scenario Outline: invalid <quantity>
          When I send a POST request to "/orders" with JSON body:
            \"\"\"
            { "quantity": <quantity> }
            \"\"\"
          Then the response status should be 400
          Examples:
            | quantity |
            | 0        |
            | -1       |
    """)
    result = project.run("--project", "api")
    assert result.code == 0, result.log
    assert [status for status, _ in result.tests.values()] == ["expected"] * 5
    assert sut.token not in everything_written(result)


FAILURES = {
    "status": ("Then the response status should be 201", ["expected status 201, got 200", '"method": "GET"']),
    "missing fields": (
        "Then the response body should contain fields:\n    | method | a.b | query[0] |",
        ["missing: a.b, query[0]"],
    ),
    "another value": ('Then the response field "method" should equal "PUT"', ['expected "PUT", got "GET"']),
    "another type": ('Then the response field "body" should equal "null"', ['expected "null", got null']),
    "no such field": ('Then the response field "x.y" should equal 1', ["x.y: there is no such field"]),
    "no match": ('Then the response field "method" should match "^P"', ['"GET" does not match ^P']),
    "unknown saved value": ('When I send a GET request to "/x/{nope}"', ["no saved value named nope"]),
    "not json": (
        'When I send a GET request to "/text"\n  Then the response field "a" should equal 1',
        ["not JSON", "just text"],
    ),
    "bad body": (
        'When I send a POST request to "/orders" with JSON body:\n    """\n    { oops\n    """',
        ["not valid JSON"],
    ),
    "relative path": ('When I send a GET request to ".evil.example/x"', ['must start with "/"']),
    "unknown service": ('Given I am authenticated to "nope"', ["no service named nope", "orders-api, web"]),
    "echoed token": (
        'When I send a GET request to "/leak"\n  Then the response status should be 200',
        ["got 500", "token was ***"],
    ),
}


def test_api_steps_fail_with_a_clear_message(project: Project, sut: Sut) -> None:
    project.connect(sut)
    background = 'Given I am authenticated to "orders-api"\n  When I send a GET request to "/echo"\n  '
    project.feature(
        "\n".join(f"Scenario: {name}\n  {background}{steps}" for name, (steps, _) in FAILURES.items())
    )
    result = project.run("--retries", "0")
    assert result.code == 1
    tests = result.tests
    for name, (_, expected) in FAILURES.items():
        status, message = tests[name]
        assert status == "unexpected", name
        for part in expected:
            assert part in message, f"{name}: {message}"
    text = everything_written(result)
    assert sut.token not in text


def test_an_outdated_token_is_refreshed_once(project: Project, sut: Sut) -> None:
    sut.given_token = "token-outdated"
    project.connect(sut)
    project.feature("""
        Scenario: works anyway
          Given I am authenticated to "orders-api"
          When I send a GET request to "/echo"
          Then the response status should be 200
          When I send a GET request to "/echo"
          Then the response status should be 200
    """)
    assert project.run().code == 0
    assert sut.token_requests == ["", "refresh=1"]


def test_a_token_that_is_always_refused(project: Project, sut: Sut) -> None:
    project.connect(sut)
    project.feature("""
        Scenario: refused
          Given I am authenticated to "orders-api"
          When I send a GET request to "/echo"
          Then the response status should be 401
    """)
    project.env["CFT_RUN_KEY"] = ""
    project.env["TOKEN_ORDERS_API"] = "outdated"  # local debugging: there is nothing to refresh
    result = project.run()
    assert result.code == 0, result.log
    assert sut.token_requests == []


def test_no_token(project: Project, sut: Sut) -> None:
    project.connect(sut)
    project.feature("""
        Scenario: a
          Given I am authenticated to "orders-api"
          When I send a GET request to "/echo"
    """)
    project.env["CFT_RUN_KEY"] = "wrong"
    assert "no token for orders-api: Unknown run key" in project.run("--retries=0").tests["a"][1]
    project.env["CFT_RUN_KEY"] = ""
    assert "TOKEN_ORDERS_API" in project.run("--retries=0").tests["a"][1]


def test_a_service_that_is_not_set_up(project: Project, sut: Sut) -> None:
    missing = {
        "kind": "api",
        "base_url": None,
        "auth_type": "none",
        "problem": "billing is not set up for qa",
    }
    project.connect(sut, sut.services(billing=missing))
    project.feature("""
        Scenario: a
          Given I am authenticated to "billing"
          When I send a GET request to "/x"
    """)
    assert "billing is not set up for qa" in project.run("--retries=0").tests["a"][1]


UI = """
    Scenario: signed in
      Given I open "/shop"
      Then I should see the heading "Welcome ada"
      When I fill in "Search" with "socks"
      And I click the button "Go"
      Then I should see the text "Found socks"
      When I click the link "Cart"
      Then I should be on "/cart"

    @signed-out
    Scenario: signed out
      Given I open "/shop"
      Then I should see the heading "Please sign in"

    Scenario: fails
      Given I open "/shop"
      Then I should see the heading "Goodbye"
"""


def test_ui_steps_with_one_login(project: Project, sut: Sut) -> None:
    project.connect(sut)
    project.env |= {"UI_USER": "ada", "UI_PASSWORD": PASSWORD}
    project.write("products/orders/login.ts", LOGIN)
    project.feature(UI, tags="@ui")
    result = project.run("--project", "api", "ui", "--retries=0")
    statuses = {name: status for name, (status, _) in result.tests.items()}
    assert statuses == {"signed in": "expected", "signed out": "expected", "fails": "unexpected"}, result.log
    assert "Goodbye" in result.tests["fails"][1]
    assert sut.logins == 1
    assert PASSWORD not in everything_written(result)
    names = {file.name for file in result.output.rglob("*")}
    assert {"report.json", "junit.xml", "index.html", "trace.zip"} <= names
    assert any(name.endswith(".png") for name in names)


def test_a_failing_login(project: Project, sut: Sut) -> None:
    project.connect(sut)
    project.env |= {"UI_USER": "ada", "UI_PASSWORD": "wrong-password"}
    project.write("products/orders/login.ts", LOGIN)
    project.feature(UI, tags="@ui")
    api = """
        Scenario: api still works
          Given I am authenticated to "orders-api"
          When I send a GET request to "/echo"
          Then the response status should be 200
    """
    project.feature(api, name="api")
    result = project.run("--retries=0")
    assert "login to web failed" in result.tests["signed in"][1].lower()
    assert result.tests["signed out"][0] == "expected"
    assert result.tests["api still works"][0] == "expected"
    assert "wrong-password" not in everything_written(result)


def test_api_runs_do_not_log_in(project: Project, sut: Sut) -> None:
    project.connect(sut)
    project.feature(UI, tags="@ui")
    api = """
        Scenario: public
          Given I am not authenticated to "orders-api"
          When I send a GET request to "/public"
          Then the response field "authorization" should equal null
    """
    project.feature(api, name="api")
    result = project.run("--project=api")
    assert result.code == 0 and sut.logins == 0
    assert list(result.tests) == ["public"]
    result = project.run("--project=ui", "--retries=0")
    assert "products/orders/login.ts is missing" in result.tests["signed in"][1]


def test_progress_and_untagged_scenarios(project: Project, sut: Sut) -> None:
    project.connect(sut)
    project.write(
        "products/orders/steps/flaky.steps.ts",
        """
        import { When } from "../../../common/fixtures.ts";
        When("it works the second time", async ({ $testInfo }) => {
          process.stdout.write("no line end");
          if ($testInfo.retry === 0) throw new Error("not yet");
        });
        When("it breaks", async () => { throw new Error("broken"); });
        """,
    )
    project.feature(
        """
        Scenario: flaky
          When it works the second time
        Scenario: broken
          When it breaks
        @skip
        Scenario: skipped
          When it breaks
        """,
        tags="@smoke",  # neither @api nor @ui: it must not be left out silently
    )
    result = project.run("--workers=1")
    assert [(e["type"], e.get("title"), e.get("status")) for e in result.progress] == [
        ("run.begin", None, None),
        ("test.retry", "Orders all > flaky", None),
        ("test.end", "Orders all > flaky", "flaky"),
        ("test.retry", "Orders all > broken", None),
        ("test.end", "Orders all > broken", "failed"),
        ("test.end", "Orders all > skipped", "skipped"),
        ("run.end", None, "failed"),
    ]
    assert result.progress[0]["total"] == 3


def test_an_undefined_step_is_reported_before_anything_runs(project: Project, sut: Sut) -> None:
    project.connect(sut)
    project.feature("Scenario: a\n  Given nobody wrote this step")
    result = project.npx("bddgen")
    assert result.code != 0
    assert "nobody wrote this step" in result.log
    assert "all.feature" in result.log
