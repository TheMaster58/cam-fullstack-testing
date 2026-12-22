"""Execute runs: check out a commit, run its tests, store the results."""

from __future__ import annotations

import asyncio
import json
import shutil
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import cam
import httpx
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.crypto import TokenCipher
from app.config import Settings
from app.db import Database
from app.environments import ResolvedService, resolve_env, resolve_services
from app.errors import AppError
from app.events import append_event
from app.git_host.base import GitHost
from app.git_host.source import RepoSource
from app.jobs import JobCancelled, JobContext
from app.models import (
    AuthType,
    Environment,
    Product,
    Run,
    RunStatus,
    Service,
    ServiceEnvironment,
    SuiteKind,
    TestResult,
    TestSuite,
)
from app.node_modules import install
from app.playwright_runner import PlaywrightResult, read_progress, run_playwright, test_user
from app.redact import Redactor
from app.report import collect
from app.runs import lock_run
from app.tokens import RunKeys, Tokens

_PROJECTS = {SuiteKind.api: ["api"], SuiteKind.ui: ["ui"], SuiteKind.mixed: ["api", "ui"]}
_LATER_S = 600  # the run key also has to last while packages are installed


def check_allowed(suite: TestSuite, environment: Environment) -> None:
    if suite.destructive and environment.is_production:
        message = (
            f"{suite.name} changes data, so it cannot run in {environment.name}, a production environment"
        )
        raise AppError(403, "production", message)


@dataclass(frozen=True)
class _Plan:
    commit_sha: str
    product: str
    environment: str
    projects: list[str]
    tags: str
    services: list[ResolvedService]
    env: dict[str, str]
    secrets: list[str]
    product_id: Any
    environment_id: Any


class Executor:
    """One per worker process, because it owns `data_dir`/execute."""

    def __init__(
        self, settings: Settings, db: Database, redis: Redis, host: GitHost | None, http: httpx.AsyncClient
    ) -> None:
        key = settings.cam_secret_key.get_secret_value()
        self._settings, self._db = settings, db
        self._secrets = cam.DbSecretBackend(key)
        self._keys = RunKeys(redis)
        self._tokens = Tokens(db, redis, self._secrets, TokenCipher(key), http)
        folder = settings.data_dir.resolve() / "execute"
        self._runs = folder / "runs"
        self._repo = RepoSource(folder / "repo", host, settings.git_identity)
        shutil.rmtree(self._runs, ignore_errors=True)  # left behind by a worker that was killed

    async def handle(self, ctx: JobContext) -> None:
        run_id = ctx.job.run_id
        async with ctx.db.begin() as session:
            run = await lock_run(session, run_id)
            run.status, run.started_at = RunStatus.running, datetime.now(UTC)
        async with ctx.db.session() as session:
            plan = await self._plan(session, run_id)
        folder = self._runs / str(run_id)
        folder.mkdir(parents=True)
        try:
            result, redact = await self._run(ctx, plan, folder)
        finally:
            await self._keys.revoke(run_id)
            await asyncio.to_thread(shutil.rmtree, folder, ignore_errors=True)
        await self._save(run_id, result, redact)
        if result.status == RunStatus.cancelled:
            raise JobCancelled

    async def _plan(self, session: AsyncSession, run_id: int) -> _Plan:
        run = await session.get_one(Run, run_id)
        suite = await session.get_one(TestSuite, run.suite_id)
        product = await session.get_one(Product, suite.product_id)
        environment = await session.get_one(Environment, run.environment_id)
        check_allowed(suite, environment)  # the settings may have changed since the run was created
        services = await resolve_services(session, product.id, environment.id)
        assert run.commit_sha
        return _Plan(
            commit_sha=run.commit_sha,
            product=product.slug,
            environment=environment.slug,
            projects=_PROJECTS[suite.kind],
            tags=suite.tag_expression,
            services=services,
            env=await resolve_env(session, self._secrets, product.id, environment.id),
            secrets=await self._secret_values(session, product, environment),
            product_id=product.id,
            environment_id=environment.id,
        )

    async def _secret_values(
        self, session: AsyncSession, product: Product, environment: Environment
    ) -> list[str]:
        names: set[str] = set()
        rows = await session.scalars(
            select(ServiceEnvironment)
            .join(Service, Service.id == ServiceEnvironment.service_id)
            .where(
                Service.product_id == product.id,
                ServiceEnvironment.environment_id == environment.id,
                ServiceEnvironment.enabled,
            )
        )
        for row in rows:
            names |= cam.secrets.find_placeholders(row.env) | (
                {row.auth_secret} if row.auth_secret else set()
            )
        return [await self._secrets.get(session, name) for name in sorted(names)]

    async def _run(self, ctx: JobContext, plan: _Plan, folder: Path) -> tuple[PlaywrightResult, Redactor]:
        run_id, timeout_s = ctx.job.run_id, self._settings.execute_timeout_s
        key = await self._keys.create(
            run_id, plan.product_id, plan.environment_id, ttl_s=timeout_s + _LATER_S
        )
        redact = Redactor([*plan.secrets, key])
        env = plan.env | {
            "CFT_API_URL": self._settings.internal_api_url,
            "CFT_RUN_ID": str(run_id),
            "CFT_RUN_KEY": key,
        }
        repo = await self._repo.newest()
        async with (
            repo.worktree(folder / "work", plan.commit_sha) as work,
            _Progress(ctx.db, run_id, redact) as progress,
        ):
            node_modules = await install(
                work.path, self._settings.node_modules_dir, ctx.cancel, user=test_user()
            )
            result = await run_playwright(
                work.path,
                folder,
                node_modules,
                product=plan.product,
                environment=plan.environment,
                services=plan.services,
                env=env,
                projects=plan.projects,
                tags=plan.tags,
                timeout_s=timeout_s,
                cancel=ctx.cancel,
                on_line=progress.line,
            )
            await self._add_tokens(redact, plan)
        output = folder / "output"
        if output.exists():
            kept = self._settings.artifacts_dir.resolve() / str(run_id)
            await asyncio.to_thread(collect, output, kept, redact)
            (kept / "log.txt").write_text(redact("\n".join(progress.log)), "utf-8", newline="\n")
        return result, redact

    async def _add_tokens(self, redact: Redactor, plan: _Plan) -> None:
        for service in plan.services:
            if service.service_env_id and service.auth_type == AuthType.client_credentials:
                if token := await self._tokens.known(service.service_env_id):
                    redact.add(token)

    async def _save(self, run_id: int, result: PlaywrightResult, redact: Redactor) -> None:
        async with self._db.begin() as session:
            run = await lock_run(session, run_id)
            if not run.status.active:
                return  # given up in the meantime
            run.totals = result.totals
            for scenario in result.results:
                values = asdict(scenario)
                for name in ("scenario_name", "failed_step", "error_message"):
                    values[name] = redact(values[name]).replace("\0", "") if values[name] else values[name]
                session.add(TestResult(run_id=run_id, **values))
            if result.status == RunStatus.cancelled:
                return  # the worker does the rest
            run.status, run.finished_at = result.status, datetime.now(UTC)
            run.error = redact(result.problem) if result.problem else None
            payload = {"totals": run.totals} | ({"error": run.error} if run.error else {})
            await append_event(session, run_id, f"run.{run.status}", payload)


_EVENTS = {"run.begin": "tests.begin", "test.retry": "test.retry", "test.end": "test.end"}
_FIELDS = ("total", "title", "status", "duration_ms")


class _Progress:
    """Turns the output into events, a few times per second. Tests can print without end, so it has limits."""

    max_lines = 2000
    max_tests = 20_000
    max_log_lines = 50_000

    def __init__(self, db: Database, run_id: int, redact: Redactor) -> None:
        self._db, self._run_id, self._redact = db, run_id, redact
        self._waiting: list[tuple[str, dict[str, Any]]] = []
        self._lines = self._tests = 0
        self.log: list[str] = []

    async def __aenter__(self) -> _Progress:
        self._task = asyncio.create_task(self._flush_regularly())
        return self

    async def __aexit__(self, *_: object) -> None:
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)
        await self._flush()

    def line(self, text: str) -> None:
        event = read_progress(text)
        if event and event["type"] == "run.end":
            return
        if event and event["type"] in _EVENTS:
            payload = {name: event[name] for name in _FIELDS if name in event}
            self._keep(f"{event['type']} {json.dumps(payload, ensure_ascii=False)}")
            if self._tests < self.max_tests:
                self._tests += 1
                self._waiting.append((_EVENTS[event["type"]], json.loads(self._redact(json.dumps(payload)))))
            return
        text = str(event.get("message")) if event else text
        self._keep(text)
        self._lines += 1
        if self._lines <= self.max_lines:
            self._waiting.append(("log", {"text": self._redact(text)}))
        elif self._lines == self.max_lines + 1:
            self._waiting.append(("log", {"text": "(there is more in log.txt)"}))

    def _keep(self, text: str) -> None:
        if len(self.log) < self.max_log_lines:
            self.log.append(text)

    async def _flush_regularly(self) -> None:
        while True:
            await asyncio.sleep(0.3)
            await asyncio.shield(self._flush())

    async def _flush(self) -> None:
        waiting, self._waiting = self._waiting, []
        if waiting:
            async with self._db.begin() as session:
                for type, payload in waiting:
                    await append_event(session, self._run_id, type, payload)
