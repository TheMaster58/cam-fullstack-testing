"""The tools that agents get from this app. Importing this module registers them with CAM."""

from __future__ import annotations

import asyncio
import codecs
import json
import shutil
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Literal, TypedDict
from urllib.parse import unquote
from uuid import UUID, uuid4

import cam
import httpx
from pydantic import BaseModel, ConfigDict, Field

from app import playwright_runner
from app.config import Settings
from app.db import Database
from app.environments import ResolvedService
from app.models import AuthType, ResultStatus
from app.playwright_runner import PlaywrightResult
from app.redact import Redactor
from app.report import ScenarioResult
from app.tokens import RunKeys, Tokens

_REQUEST_S = 60
_MAX_REDIRECTS = 5
_MAX_BODY = 20_000
_MAX_HEADERS = 4000
_MAX_READ = 1_000_000
_TESTS_S = 600
_MAX_FAILURES = 10
_MAX_ERROR = 1500
_MAX_PROBLEM = 5000
# They would change who we are, which server answers, or how the request is read.
_OUR_HEADERS = {
    *("authorization", "proxy-authorization", "cookie", "host"),
    *("connection", "content-length", "transfer-encoding", "upgrade"),
}
SUMMARY = "playwright-summary.json"


class ToolProblem(Exception):
    """What the agent did wrong, or why something cannot be done. It reads the message."""


@dataclass(frozen=True)
class Kit:
    """What all steps of a worker process share."""

    settings: Settings
    db: Database
    secrets: cam.SecretBackend
    tokens: Tokens
    run_keys: RunKeys
    http: httpx.AsyncClient  # for the services under test


@dataclass
class Browser:
    """The session that Playwright MCP starts with."""

    signed_in: bool = False
    note: str = ""  # for the agent


class RunExtras(TypedDict):
    """What tools know about the step they are called in. Made by agent_workspace.prepare()."""

    kit: Kit
    run_id: int
    step_id: UUID | None
    product_id: UUID
    product_slug: str
    environment_id: UUID
    environment_slug: str
    services: list[ResolvedService]
    env: dict[str, str]  # for tests; contains secrets
    redact: Redactor
    node_modules: Path
    private_dir: Path  # next to the agent's folder, so that its file tools cannot reach it
    output_dir: Path  # the step's folder in the test repository
    browser: Browser
    one_at_a_time: asyncio.Lock  # for the tests of this step, whose sub-agents work in parallel


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- call_api


class CallApiParams(_Params):
    service: str = Field(description='Name of the service, such as "orders-api". Not an address.')
    path: str = Field(
        description='Path below the service\'s address, such as "/v1/orders". It starts with "/".'
    )
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"] = Field(
        "GET", description="HTTP method"
    )
    query: dict[str, str] = Field(default_factory=dict, description="Query parameters")
    headers: dict[str, str] = Field(
        default_factory=dict, description="More headers. Authorization is set for you and not allowed here."
    )
    json_body: Any = Field(None, description="Body of the request, sent as JSON. Leave it out for none.")
    authenticated: bool = Field(
        True, description="Send the service's access token. Use false to see what happens without one."
    )


@cam.tool(
    description="Send a request to an API of the product under test, in the environment of this run. "
    "Returns the status, headers and body. Use it to learn how the API really answers."
)
async def call_api(params: CallApiParams, ctx: cam.RunContext) -> str:
    extras: RunExtras = ctx.extras  # type: ignore[assignment]
    kit, redact = extras["kit"], extras["redact"]
    service = _service(extras["services"], params.service)
    assert service.base_url
    for name in params.headers:
        if name.strip().lower() in _OUR_HEADERS:
            raise ToolProblem(f"The header {name.strip()} cannot be set here")
    base = httpx.URL(service.base_url)
    url = _below(base, params.path).copy_merge_params(params.query)
    headers = {"Accept": "application/json", **params.headers}
    content = None
    if "json_body" in params.model_fields_set:
        content = json.dumps(params.json_body, ensure_ascii=False).encode()
        if "content-type" not in {name.strip().lower() for name in params.headers}:
            headers["Content-Type"] = "application/json"

    async def token(refresh: bool = False) -> str | None:
        if not (params.authenticated and service.service_env_id):
            return None
        found = await kit.tokens.get(service.service_env_id, refresh=refresh)
        redact.add(*([found] if found else []))
        return found

    try:
        async with asyncio.timeout(_REQUEST_S):
            bearer = await token()
            answer = await _send(kit.http, base, params.method, url, headers, content, bearer)
            if answer.status == 401 and bearer:
                # It may have ended early. If the service refuses the new one too, the agent sees the 401.
                bearer = await token(refresh=True)
                answer = await _send(kit.http, base, params.method, url, headers, content, bearer)
    except TimeoutError:
        raise ToolProblem(f"{service.name} did not answer within {_REQUEST_S} s") from None
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        # Its message could repeat what we sent.
        raise ToolProblem(f"{service.name} cannot be reached ({type(exc).__name__})") from None
    return _show(answer, redact)


@dataclass(frozen=True)
class _Answer:
    status: int
    reason: str
    headers: list[tuple[str, str]]
    body: bytes
    complete: bool
    encoding: str | None


async def _send(
    http: httpx.AsyncClient,
    base: httpx.URL,
    method: str,
    url: httpx.URL,
    headers: dict[str, str],
    content: bytes | None,
    bearer: str | None,
) -> _Answer:
    """Follows redirects, but only inside the service."""
    if bearer:
        headers = {**headers, "Authorization": f"Bearer {bearer}"}
    for _ in range(_MAX_REDIRECTS + 1):
        async with http.stream(method, url, headers=headers, content=content, follow_redirects=False) as got:
            if not got.has_redirect_location:
                body = bytearray()
                async for chunk in got.aiter_bytes():
                    body += chunk
                    if len(body) > _MAX_READ:
                        break
                return _Answer(
                    got.status_code,
                    got.reason_phrase,
                    list(got.headers.multi_items()),
                    bytes(body[:_MAX_READ]),
                    len(body) <= _MAX_READ,
                    got.charset_encoding,
                )
            target = _redirected(base, url, got.headers["Location"])
            if got.status_code == 303 or (got.status_code in (301, 302) and method == "POST"):
                method, content = "HEAD" if method == "HEAD" else "GET", None
                headers = {k: v for k, v in headers.items() if k.lower() != "content-type"}
            url = target
    raise ToolProblem("The service redirects too often")


def _service(services: Sequence[ResolvedService], name: str) -> ResolvedService:
    found = next((s for s in services if s.name == name), None)
    if found is None:
        raise ToolProblem(f"There is no service {name!r}. There are: {', '.join(s.name for s in services)}")
    if found.problem or not found.base_url:
        raise ToolProblem(found.problem or f"{name} has no address")
    return found


def _below(base: httpx.URL, path: str) -> httpx.URL:
    """The address of `path` in the service. Raises if it could be anywhere else."""
    problem = f'The path {path!r} must start with one "/" and stay below the service\'s address'
    only_path = path.partition("?")[0]
    if not path.startswith("/") or path.startswith("//") or "#" in path or not path.isprintable():
        raise ToolProblem(problem)
    if _climbs(only_path):
        raise ToolProblem(problem)
    try:
        url = httpx.URL(str(base).rstrip("/") + path)
    except httpx.InvalidURL:
        raise ToolProblem(problem) from None
    if not _is_below(base, url):
        raise ToolProblem(problem)
    return url


def _redirected(base: httpx.URL, url: httpx.URL, location: str) -> httpx.URL:
    refused = ToolProblem("The service redirects to an address outside of it, which is not followed")
    if _climbs(location.partition("?")[0]):
        raise refused
    try:
        target = url.join(location)
    except httpx.InvalidURL:
        raise refused from None
    if not _is_below(base, target):
        raise refused
    return target.copy_with(fragment=None)


def _climbs(path: str) -> bool:
    """Has "." or ".." in it, also if it is encoded, or in a form that only some servers understand."""
    while (decoded := unquote(path)) != path:
        path = decoded
    return "\\" in path or any(part.split(";")[0] in (".", "..") for part in path.split("/"))


def _is_below(base: httpx.URL, url: httpx.URL) -> bool:
    def server(u: httpx.URL) -> tuple[str, str, int | None, bytes]:
        return u.scheme, u.host, u.port, u.userinfo

    folder = base.path.rstrip("/")
    return server(base) == server(url) and (url.path == folder or url.path.startswith(f"{folder}/"))


def _show(answer: _Answer, redact: Redactor) -> str:
    lines = [f"HTTP {answer.status} {answer.reason}".rstrip()]
    for name, value in answer.headers:
        if name.lower() == "set-cookie":
            value = f"{value.partition('=')[0]}=***"
        lines.append(f"{name.lower()}: {value}")
    text = _text(answer)
    if text is None:
        kind = next((v for k, v in answer.headers if k.lower() == "content-type"), "unknown type")
        size = f"{len(answer.body)} bytes" if answer.complete else f"more than {_MAX_READ} bytes"
        text = f"(not a text: {kind}, {size})"
    # First remove secrets, then cut: half a secret would not be found.
    shown = _cut(redact("\n".join(lines)), _MAX_HEADERS) + "\n\n"
    data = redact(text).encode()
    if len(data) <= _MAX_BODY and answer.complete:
        return shown + data.decode()
    return shown + data[:_MAX_BODY].decode("utf-8", "ignore") + "\n(there is more, which is not shown)"


def _text(answer: _Answer) -> str | None:
    try:
        decoder = codecs.getincrementaldecoder(answer.encoding or "utf-8")()
    except LookupError:
        decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        text = decoder.decode(answer.body, final=answer.complete)
    except UnicodeError:
        return None
    return None if "\0" in text else text


# --------------------------------------------------------------------------- run_playwright


class RunPlaywrightParams(_Params):
    project: Literal["api", "ui"] | None = Field(
        None, description='"ui" runs scenarios with the tag @ui, "api" all others. Leave it out for both.'
    )
    grep: str | None = Field(
        None, description="Only scenarios whose title or tags match this regular expression", max_length=500
    )
    feature_paths: list[str] = Field(
        default_factory=list,
        description='Only these files or folders, such as "products/orders/features/api/a.feature"',
        max_length=50,
    )


@cam.tool(
    description="Run the product's tests, as they are in the working folder now, against the environment of "
    "this run. Returns how many passed and why others failed. It also finds mistakes in Gherkin and missing "
    "steps."
)
async def run_playwright(params: RunPlaywrightParams, ctx: cam.RunContext) -> str:
    extras: RunExtras = ctx.extras  # type: ignore[assignment]
    files = [_feature_path(ctx.workdir, extras["product_slug"], path) for path in params.feature_paths]
    async with extras["one_at_a_time"], _cancel_event(ctx) as cancel:
        result = await _run_tests(params, files, ctx.workdir, extras, cancel)
        redact = extras["redact"]
        redact.add(*await extras["kit"].tokens.known_for(extras["services"]))
        summary = _summarize(result, params, redact)
        file = extras["output_dir"] / SUMMARY
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", "utf-8", newline="\n")
        await ctx.emit("tests.end", {"status": summary["status"], "totals": summary["totals"]})
        note = ""
        if params.project != "api" and not extras["browser"].signed_in and not cancel.is_set():
            await prepare_browser(extras, ctx.workdir, cancel)
            if extras["browser"].signed_in:
                note = "\n\nThe browser is signed in from now on: call browser_close, then open a page again."
    return _describe(summary) + note


async def _run_tests(
    params: RunPlaywrightParams, files: list[str], workdir: Path, extras: RunExtras, cancel: asyncio.Event
) -> PlaywrightResult:
    kit, run_id = extras["kit"], extras["run_id"]
    key = await kit.run_keys.create(
        run_id, extras["product_id"], extras["environment_id"], ttl_s=_TESTS_S + 60
    )
    extras["redact"].add(key)
    try:
        async with _scratch(extras["private_dir"]) as folder:
            return await playwright_runner.run_playwright(
                workdir,
                folder,
                extras["node_modules"],
                product=extras["product_slug"],
                environment=extras["environment_slug"],
                services=extras["services"],
                env=extras["env"]
                | {
                    "CFT_API_URL": kit.settings.internal_api_url,
                    "CFT_RUN_ID": str(run_id),
                    "CFT_RUN_KEY": key,
                },
                projects=[params.project] if params.project else ["api", "ui"],
                tags="",
                files=files,
                grep=params.grep,
                timeout_s=_TESTS_S,
                cancel=cancel,
                on_line=lambda _: None,
            )
    finally:
        await kit.run_keys.revoke(run_id)


def _feature_path(workdir: Path, product: str, path: str) -> str:
    folder = PurePosixPath("products", product, "features")
    asked = PurePosixPath(path)
    inside = ".." not in asked.parts and (asked == folder or folder in asked.parents)
    if not inside or "\\" in path or not (workdir / asked).exists():
        raise ToolProblem(f"There is no feature {path!r}. Features are in {folder}/")
    return str(asked)


def _summarize(result: PlaywrightResult, params: RunPlaywrightParams, redact: Redactor) -> dict[str, Any]:
    problem = result.problem
    if problem == playwright_runner.NO_SCENARIOS:
        problem = "No scenario matches the project, grep and feature_paths"
    failures = [r for r in result.results if r.status == ResultStatus.failed]
    return {
        "status": str(result.status),
        "problem": _cut(redact(problem), _MAX_PROBLEM) if problem else None,
        "totals": result.totals,
        "failures": [_failure(r, redact) for r in failures[:_MAX_FAILURES]],
        "asked_for": params.model_dump(),
    }


def _failure(result: ScenarioResult, redact: Redactor) -> dict[str, str]:
    return {
        "feature": result.feature_path,
        "scenario": redact(result.scenario_name),
        "project": result.project,
        "step": redact(result.failed_step or ""),
        "error": _cut(redact(result.error_message or ""), _MAX_ERROR),
    }


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[:limit]} …"


def _describe(summary: dict[str, Any]) -> str:
    counts = ", ".join(f"{n} {name.replace('_', ' ')}" for name, n in summary["totals"].items() if n)
    lines = [f"{summary['status']}: {counts or summary['problem'] or 'no tests ran'}"]
    if counts and summary["problem"]:
        lines.append(summary["problem"])
    for failure in summary["failures"]:
        lines += [
            "",
            f"[{failure['project']}] {failure['scenario']} ({failure['feature']})",
            f"  failed at: {failure['step'] or 'unknown'}",
            *(f"  {line}" for line in failure["error"].splitlines()),
        ]
    hidden = summary["totals"][ResultStatus.failed] - len(summary["failures"])
    if hidden > 0:
        lines += ["", f"({hidden} more failures are not shown)"]
    return "\n".join(lines)


# --------------------------------------------------------------------------- the browser of Playwright MCP

_NOBODY: dict[str, Any] = {"cookies": [], "origins": []}
_SIGN_IN_S = 120


async def prepare_browser(extras: RunExtras, workdir: Path, cancel: asyncio.Event) -> None:
    """Signs in with the product's login.ts and leaves the session where Playwright MCP looks for it."""
    browser, redact = extras["browser"], extras["redact"]
    state: dict[str, Any] | str = _NOBODY
    code = f"products/{extras['product_slug']}/login.ts"
    if any(s.auth_type == AuthType.ui_login and not s.problem for s in extras["services"]):
        if not (workdir / code).is_file():
            browser.note = (
                f"The website needs a login, but {code} is missing, so the browser is not signed in. To test "
                "pages behind the login, write it first (the README shows how), then call run_playwright."
            )
        else:
            async with _scratch(extras["private_dir"]) as folder:
                state = await playwright_runner.sign_in(
                    workdir,
                    folder,
                    extras["node_modules"],
                    product=extras["product_slug"],
                    environment=extras["environment_slug"],
                    services=extras["services"],
                    env=extras["env"],
                    timeout_s=_SIGN_IN_S,
                    cancel=cancel,
                )
            if isinstance(state, str):
                browser.note = f"The browser is not signed in. {_cut(redact(state), _MAX_ERROR)}"
                state = _NOBODY
            else:
                browser.signed_in = True
                browser.note = "The browser is signed in as the test user."
                values = [str(c.get("value", "")) for c in state["cookies"] if isinstance(c, dict)]
                redact.add(*(value for value in values if len(value) >= 8))
    file = extras["private_dir"] / "state.json"
    file.write_text(json.dumps(state), "utf-8")
    file.chmod(0o600)
    playwright_runner.give_to_test_user(file)


@asynccontextmanager
async def _scratch(private_dir: Path) -> AsyncIterator[Path]:
    folder = private_dir / uuid4().hex[:8]
    folder.mkdir()
    try:
        yield folder
    finally:
        await asyncio.to_thread(shutil.rmtree, folder, ignore_errors=True)


@asynccontextmanager
async def _cancel_event(ctx: cam.RunContext) -> AsyncIterator[asyncio.Event]:
    event = asyncio.Event()

    async def watch() -> None:
        while not ctx.cancelled:  # noqa: ASYNC110
            await asyncio.sleep(0.2)
        event.set()

    task = asyncio.create_task(watch())
    try:
        yield event
    finally:
        task.cancel()
