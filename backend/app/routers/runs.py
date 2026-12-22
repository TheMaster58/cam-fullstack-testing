from __future__ import annotations

import asyncio
import secrets
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import ColumnElement, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import reviews
from app.auth.deps import CurrentUser, Db, Qa
from app.errors import AppError
from app.events import stream, to_sse
from app.models import (
    Environment,
    JobKind,
    Product,
    ResultStatus,
    Run,
    RunStatus,
    RunStep,
    TestResult,
    TestSuite,
    User,
)
from app.routers.common import Out
from app.routers.steps import StepOut

router = APIRouter(prefix="/runs", tags=["runs"])
_KEEP_ALIVE_S = 15
_REPORT_KEY_S = 3600
# Test code has written these files. In a sandbox their scripts cannot act as the signed-in user.
_SANDBOX = {
    "Content-Security-Policy": "sandbox allow-scripts allow-downloads",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "private, no-store",
}
# A sandboxed page has no localStorage, and Playwright's report stops without it.
_STORAGE = """<script>(() => { const make = () => { const m = new Map(); return {
  getItem: k => m.get(k) ?? null, setItem: (k, v) => void m.set(k, String(v)),
  removeItem: k => void m.delete(k),
  clear: () => m.clear(), key: i => [...m.keys()][i] ?? null, get length() { return m.size; } }; };
  for (const n of ["localStorage", "sessionStorage"]) Object.defineProperty(window, n, { value: make() });
})()</script>"""


class SuiteRef(Out):
    id: UUID
    name: str


class NamedRef(SuiteRef):
    slug: str


class RunOut(Out):
    id: int
    kind: JobKind
    status: RunStatus
    suite: SuiteRef | None
    product: NamedRef | None
    environment: NamedRef | None
    ref: str | None
    commit_sha: str | None
    totals: dict[ResultStatus, int] | None
    error: str | None
    cancel_requested: bool
    triggered_by: str | None  # GitHub login
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class AttachmentOut(BaseModel):
    name: str
    content_type: str
    path: str  # for /runs/{id}/artifacts/{path}


class ResultOut(Out):
    id: UUID
    project: str
    feature_path: str
    feature_name: str
    scenario_name: str
    tags: list[str]
    status: ResultStatus
    duration_ms: int
    retries: int
    failed_step: str | None
    error_message: str | None
    attachments: list[AttachmentOut]


async def load_runs(db: AsyncSession, *where: ColumnElement[bool], limit: int = 1) -> list[RunOut]:
    """The newest first."""
    rows = await db.execute(
        select(Run, TestSuite, Product, Environment, User.login)
        .outerjoin(TestSuite, TestSuite.id == Run.suite_id)
        .outerjoin(Product, Product.id == TestSuite.product_id)
        .outerjoin(Environment, Environment.id == Run.environment_id)
        .outerjoin(User, User.id == Run.triggered_by)
        .where(*where)
        .order_by(Run.id.desc())
        .limit(limit)
    )
    names = ("id", "kind", "status", "ref", "commit_sha", "totals", "error")
    times = ("created_at", "started_at", "finished_at")
    return [
        RunOut(
            **{name: getattr(run, name) for name in names + times},
            suite=SuiteRef.model_validate(suite) if suite else None,
            product=NamedRef.model_validate(product) if product else None,
            environment=NamedRef.model_validate(environment) if environment else None,
            cancel_requested=run.cancel_requested_at is not None,
            triggered_by=login,
        )
        for run, suite, product, environment, login in rows
    ]


@router.get("")
async def list_runs(
    user: CurrentUser,
    db: Db,
    product_id: UUID | None = None,
    suite_id: UUID | None = None,
    environment_id: UUID | None = None,
    status: Annotated[list[RunStatus] | None, Query()] = None,
    before: int | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[RunOut]:
    """`before` is the id of the last run on the previous page."""
    where = [
        condition
        for value, condition in (
            (product_id, TestSuite.product_id == product_id),
            (suite_id, Run.suite_id == suite_id),
            (environment_id, Run.environment_id == environment_id),
            (status, Run.status.in_(status or [])),
            (before, Run.id < (before or 0)),
        )
        if value is not None
    ]
    return await load_runs(db, *where, limit=limit)


@router.get("/{run_id}")
async def get_run(run_id: int, user: CurrentUser, db: Db) -> RunOut:
    found = await load_runs(db, Run.id == run_id)
    if not found:
        raise AppError(404, "not_found", f"Run #{run_id} not found")
    return found[0]


@router.get("/{run_id}/steps")
async def get_steps(run_id: int, user: CurrentUser, db: Db) -> list[StepOut]:
    """The agents of a generate run, in order."""
    rows = await db.scalars(select(RunStep).where(RunStep.run_id == run_id).order_by(RunStep.position))
    return [StepOut.model_validate(row) for row in rows]


@router.get("/{run_id}/results")
async def get_results(run_id: int, user: CurrentUser, db: Db) -> list[ResultOut]:
    rows = await db.scalars(
        select(TestResult)
        .where(TestResult.run_id == run_id)
        .order_by(TestResult.feature_name, TestResult.scenario_name, TestResult.project)
    )
    return [ResultOut.model_validate(row, from_attributes=True) for row in rows]


class HistoryOut(Out):
    run_id: int
    status: ResultStatus
    duration_ms: int


@router.get("/{run_id}/results/{result_id}/history")
async def get_history(run_id: int, result_id: UUID, user: CurrentUser, db: Db) -> list[HistoryOut]:
    """The same scenario in the last 20 runs in the same environment, the newest first."""
    result = await db.get(TestResult, result_id)
    if result is None or result.run_id != run_id:
        raise AppError(404, "not_found", "Result not found")
    run = await db.get_one(Run, run_id)
    rows = await db.scalars(
        select(TestResult)
        .join(Run, Run.id == TestResult.run_id)
        .where(
            Run.environment_id == run.environment_id,
            TestResult.feature_path == result.feature_path,
            TestResult.scenario_name == result.scenario_name,
            TestResult.project == result.project,
        )
        .order_by(Run.id.desc())
        .limit(20)
    )
    return [HistoryOut.model_validate(row) for row in rows]


@router.get("/{run_id}/artifacts/{path:path}", response_class=FileResponse)
async def get_artifact(run_id: int, path: str, request: Request, user: CurrentUser) -> Response:
    """Always a download, and harmless if a browser shows it anyway."""
    file = _file(request, run_id, path)
    return FileResponse(file, filename=file.name, headers=_SANDBOX)


@router.get("/{run_id}/report", status_code=303, response_class=RedirectResponse)
async def open_report(run_id: int, request: Request, user: CurrentUser) -> Response:
    """Leads to the HTML report, at an address that works for an hour.

    The report runs in a sandbox, and browsers do not send our cookie with its requests.
    """
    _file(request, run_id, "html/index.html")
    key = secrets.token_urlsafe(24)
    await request.app.state.redis.set(f"report:{key}", run_id, ex=_REPORT_KEY_S)
    return RedirectResponse(f"/api/runs/{run_id}/report/{key}/index.html", 303, {"Cache-Control": "no-store"})


@router.get("/{run_id}/report/{key}/{path:path}", response_class=HTMLResponse, include_in_schema=False)
async def get_report(run_id: int, key: str, path: str, request: Request) -> Response:
    if await request.app.state.redis.get(f"report:{key}") != str(run_id):
        raise AppError(401, "report_expired", "Open the report again from the page of the run")
    file = _file(request, run_id, path, below="html")
    if file.suffix != ".html":
        # The report has no origin of its own, so its requests count as foreign. They need the key anyway.
        return FileResponse(file, headers=_SANDBOX | {"Access-Control-Allow-Origin": "*"})
    page = await asyncio.to_thread(file.read_text, "utf-8")
    return HTMLResponse(page.replace("<head>", f"<head>{_STORAGE}", 1), headers=_SANDBOX)


def _file(request: Request, run_id: int, path: str, below: str = "") -> Path:
    folder: Path = request.app.state.settings.artifacts_dir.resolve() / str(run_id) / below
    try:
        file = (folder / path).resolve()
        if file.is_relative_to(folder) and file.is_file():
            return file
    except (OSError, ValueError):
        pass  # not a possible name
    raise AppError(404, "not_found", "The file does not exist, or it was deleted because of its age")


class CancelOut(BaseModel):
    status: RunStatus
    cancel_requested: bool


@router.post("/{run_id}/cancel", status_code=202)
async def cancel(run_id: int, request: Request, user: Qa) -> CancelOut:
    run = await reviews.cancel(request.app.state.db, request.app.state.git_host, run_id, user)
    return CancelOut(status=run.status, cancel_requested=run.cancel_requested_at is not None)


@router.get("/{run_id}/events", response_class=StreamingResponse)
async def events(
    run_id: int, request: Request, user: CurrentUser, db: Db, last_event_id: Annotated[int, Header()] = 0
) -> StreamingResponse:
    """Server-sent events. Browsers reconnect by themselves and then send the id of the last event."""
    if await db.get(Run, run_id) is None:
        raise AppError(404, "not_found", f"Run #{run_id} not found")
    await db.close()  # the stream may stay open for an hour
    state = request.app.state

    async def body() -> AsyncIterator[str]:
        source = stream(state.db, state.redis, run_id, last_event_id)
        pending = asyncio.ensure_future(anext(source, None))
        try:
            while True:
                done, _ = await asyncio.wait({pending}, timeout=_KEEP_ALIVE_S)
                if not done:
                    yield ": still here\n\n"  # keeps proxies from closing a quiet connection
                    continue
                event = pending.result()
                if event is None:
                    yield "event: end\ndata: {}\n\n"
                    return
                yield to_sse(event)
                pending = asyncio.ensure_future(anext(source, None))
        finally:
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
            await source.aclose()

    headers = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    return StreamingResponse(body(), media_type="text/event-stream", headers=headers)
