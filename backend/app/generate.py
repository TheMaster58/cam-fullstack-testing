"""Generate runs: agents change the test repository, and people review it as a merge request."""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, cast

import cam
import httpx
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import logs, orchestrator
from app.agent_workspace import briefing, prepare
from app.auth.crypto import TokenCipher
from app.config import Settings
from app.db import Database
from app.environments import secret_values
from app.errors import AppError
from app.events import append_event, publish_live
from app.git_host.base import MR, GitHost, GitHostError
from app.git_host.repo import ArtifactsRepo, Worktree
from app.git_host.source import RepoSource
from app.jobs import JobCancelled, JobContext, Work
from app.models import Environment, Job, JobStatus, Product, Run, RunStep, TestSuite, User
from app.playwright_runner import check_gherkin
from app.redact import Redactor
from app.reviews import close_mr
from app.rules import allowed, check_changes, check_links, find_secrets
from app.runs import lock_run
from app.step_files import StepText, describe, describe_attempt, hide_tokens, step_folder, to_yaml
from app.tokens import RunKeys, Tokens
from app.tools import Kit, RunExtras

logger = logging.getLogger(__name__)

SIGN_IN_AGAIN = "GitHub no longer accepts your sign-in. Sign in again and press Re-run."
_LIVE = ("message.delta", "reasoning.delta")
_MAX_TEXT = 20_000  # per text in an event
_FIX = (
    "Your work was not accepted. It is still in the working folder, except for changes to files that you "
    "must not change: those were undone. Correct only these problems:\n\n{problems}"
)


@dataclass(frozen=True)
class _Plan:
    """What a job has to know. The steps share a branch and a merge request."""

    steps: list[RunStep]
    pipeline_id: Any
    product_id: Any
    environment_id: Any
    input: str
    runs_path: str
    run_info: dict[str, Any]  # for run.yaml
    about: StepText
    previous_output: str | None
    previous_merge: str | None
    token: str | None  # GitHub, of the user who started this attempt
    secrets: list[str]
    reviewer: str | None  # in GitLab: whoever started the run

    @property
    def branch(self) -> str:
        assert self.steps[-1].branch
        return self.steps[-1].branch

    def folder(self, step: RunStep) -> str:
        return step_folder(self.runs_path, step)

    @property
    def folders(self) -> list[str]:
        return [self.folder(step) for step in self.steps]


class Generator:
    """One per worker process, because it owns `data_dir`/generate."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        redis: Redis,
        host: GitHost | None,
        http: httpx.AsyncClient,
        runtime: cam.Runtime,
    ) -> None:
        key = settings.cam_secret_key.get_secret_value()
        self._settings, self.db, self.redis = settings, db, redis
        self._host, self.runtime = host, runtime
        self._cipher = TokenCipher(key)
        secrets = cam.DbSecretBackend(key)
        tokens = Tokens(db, redis, secrets, self._cipher, http)
        self.kit = Kit(settings, db, secrets, tokens, RunKeys(redis), http)
        # CAM keeps its session while an agent works. Without a transaction this holds nothing up.
        self.no_transactions = db.engine.execution_options(isolation_level="AUTOCOMMIT")
        folder = settings.data_dir.resolve() / "generate"
        self._runs = folder / "runs"
        self._repo = RepoSource(folder / "repo", host, settings.git_identity)
        shutil.rmtree(self._runs, ignore_errors=True)  # left behind by a worker that was killed

    @property
    def work(self) -> Work:
        return Work(self.handle, orchestrator.job_failed, orchestrator.job_cancelled)

    async def handle(self, ctx: JobContext) -> None:
        step_id = ctx.job.step_id
        assert step_id
        async with self.db.begin() as session:
            await orchestrator.step_started(session, step_id)
        async with self.db.session() as session:
            plan = await self._plan(session, ctx.job)
        folder = self._runs / ctx.job.id.hex[:12]
        await asyncio.to_thread(folder.mkdir, parents=True)
        try:
            with logs.about(step=plan.about.position):
                await self._run(ctx, plan, folder)
        finally:
            await asyncio.to_thread(shutil.rmtree, folder, ignore_errors=True)

    async def _plan(self, session: AsyncSession, job: Job) -> _Plan:
        run = await session.get_one(Run, job.run_id)
        suite = await session.get_one(TestSuite, run.suite_id)
        product = await session.get_one(Product, suite.product_id)
        environment = await session.get_one(Environment, run.environment_id)
        query = select(RunStep).where(RunStep.run_id == run.id).order_by(RunStep.position)
        everything = list(await session.scalars(query))
        steps = await orchestrator.current_steps(session, run)
        before = [step for step in everything if step.position < steps[0].position]
        user = await session.get_one(User, steps[0].triggered_by)
        starter = await session.get_one(User, run.triggered_by)
        pipeline = await session.get(cam.models.Pipeline, run.pipeline_id) if run.pipeline_id else None
        if pipeline is None:
            raise AppError(409, "pipeline_changed", "The pipeline of this run was deleted")
        assert run.input and run.runs_path
        link = f"{self._settings.frontend_origin}/runs/{run.id}"
        return _Plan(
            steps=steps,
            pipeline_id=pipeline.id,
            product_id=product.id,
            environment_id=environment.id,
            input=run.input,
            runs_path=run.runs_path,
            run_info={
                "run": run.id,
                "suite": suite.name,
                "environment": environment.slug,
                "triggered_by": starter.login,
                "pipeline": pipeline.name,
                "input": run.input,
                "link": link,
            },
            about=StepText(
                run_id=run.id,
                position=steps[-1].position,
                count=len(everything),
                agent=steps[-1].agent_name,
                attempt=steps[-1].attempt,
                suite=suite.name,
                product=product.slug,
                environment=environment.name,
                pipeline=pipeline.name,
                triggered_by=user.login,
                link=link,
            ),
            previous_output=before[-1].output_md if before else None,
            previous_merge=before[-1].merge_sha if before else None,
            token=self._cipher.decrypt(user.token_ciphertext) if user.token_ciphertext else None,
            secrets=await secret_values(session, self.kit.secrets, product.id, environment.id),
            reviewer=starter.gitlab_username,
        )

    async def _run(self, ctx: JobContext, plan: _Plan, folder: Path) -> None:
        repo = await self._newest(plan)
        old = await _head(repo, plan.branch)
        fresh = plan.steps[0].fresh or old is None
        start = self._settings.gitlab_default_branch if fresh else plan.branch
        async with repo.worktree(folder / "work", start, plan.branch) as tree:
            attempt = _Attempt(self, ctx, plan, tree, folder)
            await attempt.work()
            trailers = {"Triggered-by": plan.about.triggered_by}
            head = await tree.commit(f"Run #{plan.about.run_id}, {plan.about.name}", trailers)
            assert head  # step.yaml has the number of the attempt
            await self._check_ours(ctx)
            await tree.push(expected=old if fresh else None)
        mr = await self._merge_request(plan, attempt)
        async with self.db.begin() as session:
            await self._lock_ours(session, ctx.job)
            assert ctx.job.step_id
            kept = await orchestrator.step_pushed(session, ctx.job.step_id, mr, head, attempt.results)
        if not kept and self._host:
            await close_mr(self._host, mr.iid)

    async def _newest(self, plan: _Plan) -> ArtifactsRepo:
        """With the merged work of the step before."""
        for _ in range(10):
            repo = await self._repo.newest()
            main = self._settings.gitlab_default_branch
            if not plan.previous_merge or await repo.contains(main, plan.previous_merge):
                return repo
            await asyncio.sleep(1)
        message = "The merged work of the step before is not on the main branch. Press Re-run in a minute."
        raise AppError(409, "merge_missing", message)

    async def _merge_request(self, plan: _Plan, attempt: _Attempt) -> MR:
        assert self._host
        outputs = [(result.agent, result.output) for result in attempt.results]
        # Not by its number: a worker can disappear before it has saved that.
        if mr := await self._host.find_mr(plan.branch):
            await self._host.comment(mr.iid, describe_attempt(plan.about, outputs))
            await self._host.set_draft(mr.iid, False)
            return mr
        mr = await self._host.open_mr(
            plan.branch,
            self._settings.gitlab_default_branch,
            plan.about.title,
            describe(plan.about, outputs, attempt.changed, attempt.tests, await self._versions(attempt)),
            plan.about.labels,
        )
        if plan.reviewer:
            try:
                if not await self._host.ask_reviewer(mr.iid, plan.reviewer):
                    logger.warning("GitLab does not know the user %s", plan.reviewer)
            except GitHostError as exc:
                logger.warning("Nobody was asked to review !%s: %s", mr.iid, exc.message)
        return mr

    async def _versions(self, attempt: _Attempt) -> dict[str, int]:
        ids = {agent: id for result in attempt.results for agent, id in result.prompt_version_ids.items()}
        version = cam.models.PromptVersion
        async with self.db.session() as session:
            rows = await session.execute(
                select(version.id, version.version).where(version.id.in_(ids.values()))
            )
            numbers = {str(id): number for id, number in rows}
        return {agent: numbers[id] for agent, id in ids.items() if id in numbers}

    async def _check_ours(self, ctx: JobContext) -> None:
        """A job that was given up or cancelled must not push."""
        if ctx.cancel.is_set():
            raise JobCancelled
        async with self.db.begin() as session:
            await self._lock_ours(session, ctx.job)

    async def _lock_ours(self, session: AsyncSession, job: Job) -> None:
        await lock_run(session, job.run_id)
        status = await session.scalar(select(Job.status).where(Job.id == job.id))
        if status != JobStatus.running:
            raise JobCancelled


class _Attempt:
    """The agents' work in one folder, until it follows the rules."""

    def __init__(
        self, generator: Generator, ctx: JobContext, plan: _Plan, tree: Worktree, folder: Path
    ) -> None:
        self._g, self._ctx, self._plan, self._tree, self._folder = generator, ctx, plan, tree, folder
        self._new_run = not (tree.path / plan.runs_path / "run.yaml").exists()
        self.results: list[cam.StepResult] = []
        self.changed: dict[str, str] = {}
        self.tests: dict[str, Any] | None = None  # the agents' last test run

    async def work(self) -> None:
        plan = self._plan
        first = plan.steps[0]
        self._extras = await prepare(
            self._g.kit,
            run_id=plan.about.run_id,
            step_id=first.id,
            product_id=plan.product_id,
            environment_id=plan.environment_id,
            workdir=self._tree.path,
            private_dir=self._folder / "private",
            output_dir=self._tree.path / plan.folder(first),
            cancel=self._ctx.cancel,
        )
        self._redact = self._extras["redact"]
        if plan.token:
            self._redact.add(plan.token)
        previous = plan.previous_output
        for step in plan.steps:
            result = await self._agent(step, previous, step.feedback)
            self.results.append(result)
            previous = result.output
        if not (problems := await self._problems()):
            return
        last = plan.steps[-1]
        await self._store("rules.broken", {"problems": problems}, last.agent_name, last)
        before = self.results[-2].output if len(self.results) > 1 else plan.previous_output
        fixed = await self._agent(last, before, _FIX.format(problems=_list(problems)))
        output = f"{self.results[-1].output}\n\n{fixed.output}"
        self.results[-1] = replace(fixed, output=output)
        if problems := await self._problems():
            message = f"The result breaks the rules, also after a correction:\n{_list(problems)}"
            raise AppError(422, "rules", message)

    async def _agent(self, step: RunStep, previous: str | None, feedback: str | None) -> cam.StepResult:
        output_dir = self._tree.path / self._plan.folder(step)
        output_dir.mkdir(parents=True, exist_ok=True)
        extras = cast(RunExtras, {**self._extras, "step_id": step.id, "output_dir": output_dir})

        async def token(reason: str) -> str:
            if self._plan.token is None:
                raise AppError(401, "sign_in_again", SIGN_IN_AGAIN)
            return self._plan.token

        async def on_event(event: cam.Event) -> None:
            await self._store(event.type, event.data, event.agent, step)

        try:
            async with AsyncSession(self._g.no_transactions) as session:
                result = await self._g.runtime.run_step(
                    session,
                    self._plan.pipeline_id,
                    step.position,
                    input=f"{briefing(extras)}\n# Your task\n\n{self._plan.input}",
                    workdir=self._tree.path,
                    previous_output=previous,
                    feedback=feedback,
                    token_provider=token,
                    on_event=on_event,
                    extras=extras,
                    cancel_event=self._ctx.cancel,
                    run_id=str(self._plan.about.run_id),
                )
        except cam.Cancelled:
            raise
        except cam.AuthError:
            raise AppError(401, "sign_in_again", SIGN_IN_AGAIN) from None
        except cam.CamError as exc:
            raise AppError(502, "agent_failed", self._redact(str(exc))) from None
        return replace(result, output=hide_tokens(self._redact(result.output)).replace("\0", ""))

    async def _problems(self) -> list[str]:
        """Which rules the changes break, in words for the agent. Undoes changes that are not allowed."""
        plan, product = self._plan, self._plan.about.product
        run_file = f"{plan.runs_path}/run.yaml"
        changes = await self._tree.changes()
        if self._new_run:  # we write it below
            changes = [change for change in changes if change.path != run_file]
        self.changed = {change.path: change.kind for change in changes}
        problems = check_changes(self.changed, product, *plan.folders)
        problems += check_links(changes, product, *plan.folders)
        await self._tree.undo(
            [
                change.path
                for change in changes
                if not allowed(change.path, product, *plan.folders)
                or check_links([change], product, *plan.folders)
            ]
        )
        await asyncio.to_thread(self._write_files, run_file)
        known = [*plan.secrets, *await self._g.kit.tokens.known_for(self._extras["services"])]
        known += [plan.token] if plan.token else []
        problems += find_secrets(await self._tree.diff(), known)
        if not problems and any(not path.startswith(f"{plan.runs_path}/") for path in self.changed):
            problems += await self._gherkin()
        return problems

    async def _gherkin(self) -> list[str]:
        product = self._plan.about.product
        features = self._tree.path / "products" / product / "features"
        if not await asyncio.to_thread(lambda: any(features.rglob("*.feature"))):
            return []
        folder = self._extras["private_dir"] / "gherkin"
        await asyncio.to_thread(folder.mkdir)
        try:
            problem = await check_gherkin(
                self._tree.path,
                folder,
                self._extras["node_modules"],
                product=product,
                environment=self._extras["environment_slug"],
                services=self._extras["services"],
                env=self._extras["env"],
                cancel=self._ctx.cancel,
            )
        finally:
            await asyncio.to_thread(shutil.rmtree, folder, ignore_errors=True)
        if self._ctx.cancel.is_set():
            raise JobCancelled
        return [self._redact(problem)[-5000:]] if problem else []

    def _write_files(self, run_file: str) -> None:
        plan, root = self._plan, self._tree.path.resolve()
        files = {}
        if self._new_run:
            info = {
                k: hide_tokens(self._redact(v)) if isinstance(v, str) else v for k, v in plan.run_info.items()
            }
            files[run_file] = to_yaml(info)
        for step, result in zip(plan.steps, self.results, strict=True):
            files[f"{plan.folder(step)}/output.md"] = result.output.rstrip() + "\n"
            files[f"{plan.folder(step)}/step.yaml"] = to_yaml(
                {
                    "step": step.step_name,
                    "agent": step.agent_name,
                    "attempt": step.attempt,
                    "triggered_by": plan.about.triggered_by,
                    "prompt_versions": result.prompt_version_ids,
                    "feedback": hide_tokens(self._redact(step.feedback)) if step.feedback else None,
                }
            )
        for name, text in files.items():
            file = self._tree.path / name
            if not file.parent.resolve().is_relative_to(root) or file.is_symlink():
                raise AppError(422, "rules", f"{name} is not a normal file")
            file.write_text(text, "utf-8", newline="\n")

    async def _store(self, type: str, data: dict[str, Any], agent: str, step: RunStep) -> None:
        if type == "idle" or type.startswith("sdk."):
            return
        run_id = self._plan.about.run_id
        payload = _clean(json.loads(json.dumps(data, default=str)), self._redact)
        if type in _LIVE:
            await publish_live(self._g.redis, run_id, type, payload, step_id=step.id, agent=agent)
            return
        if type == "tests.end":
            self.tests = payload
        async with self._g.db.begin() as session:
            await append_event(session, run_id, type, payload, step_id=step.id, agent=agent)


def _clean(value: Any, redact: Redactor) -> Any:
    """Without secrets, without what Postgres refuses, and not endlessly long."""
    if isinstance(value, str):
        text = redact(value).replace("\0", "")
        return text if len(text) <= _MAX_TEXT else f"{text[:_MAX_TEXT]} …"
    if isinstance(value, dict):
        return {str(_clean(key, redact)): _clean(entry, redact) for key, entry in value.items()}
    if isinstance(value, list):
        return [_clean(entry, redact) for entry in value]
    return value


def _list(problems: Sequence[str]) -> str:
    shown = [f"- {problem}" for problem in problems[:20]]
    return "\n".join(shown + ([f"- and {len(problems) - 20} more"] if len(problems) > 20 else []))


async def _head(repo: ArtifactsRepo, branch: str) -> str | None:
    try:
        return await repo.resolve(branch)
    except GitHostError:
        return None
