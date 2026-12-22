"""Takes jobs from the queue and runs them: python -m app.worker execute|generate"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import socket
import tempfile
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

import cam
import httpx
from redis.asyncio import Redis
from sqlalchemy import func, select, update

from app import discovery, logs, poller, retention
from app.cam_setup import running_cam
from app.config import forget_secrets, get_settings
from app.db import Database
from app.errors import AppError
from app.execute import Executor
from app.generate import Generator
from app.jobs import JobCancelled, JobContext, Work, claim
from app.models import Job, JobKind, JobStatus, Run
from app.runs import lock_run

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Timings:
    poll_s: float = 1
    beat_s: float = 5
    lost_after_s: float = 60  # without a heartbeat
    cancel_grace_s: float = 30  # after that, a job that does not react is stopped
    shutdown_grace_s: float = 20  # less than Docker's stop_grace_period


@dataclass
class _Running:
    ctx: JobContext
    task: asyncio.Task[None] | None = None
    reason: Literal["user", "shutdown", "lost"] | None = None  # why it was told to stop
    stopped_at: float = 0

    def stop(self, reason: Literal["user", "shutdown", "lost"]) -> None:
        if self.reason is None:
            self.reason, self.stopped_at = reason, time.monotonic()
            self.ctx.cancel.set()


async def run_worker(
    db: Database,
    redis: Redis,
    work: Mapping[JobKind, Work],
    concurrency: int,
    stop: asyncio.Event,
    timings: Timings | None = None,
    alive_file: Path | None = None,
) -> None:
    """Works until `stop` is set, then ends the running jobs."""
    await _Worker(db, redis, work, concurrency, timings or Timings(), alive_file).run(stop)


class _Worker:
    def __init__(
        self,
        db: Database,
        redis: Redis,
        work: Mapping[JobKind, Work],
        concurrency: int,
        timings: Timings,
        alive_file: Path | None,
    ) -> None:
        self._db, self._redis, self._work, self._concurrency = db, redis, work, concurrency
        self._t, self._alive_file = timings, alive_file
        self._id = f"{socket.gethostname()}-{uuid4().hex[:8]}"
        self._running: dict[UUID, _Running] = {}

    async def run(self, stop: asyncio.Event) -> None:
        logger.info("Worker %s started for %s", self._id, ", ".join(self._work) or "nothing yet")
        next_beat = 0.0
        while not stop.is_set():
            try:
                if time.monotonic() >= next_beat:
                    await self._beat()
                    next_beat = time.monotonic() + self._t.beat_s
                while len(self._running) < self._concurrency and await self._start_next():
                    pass
            except Exception:
                logger.exception("Worker %s: trying again soon", self._id)  # e.g. the database restarts
            try:
                await asyncio.wait_for(stop.wait(), self._t.poll_s)
            except TimeoutError:
                pass
        await self._shut_down()

    async def _start_next(self) -> bool:
        async with self._db.begin() as session:
            job = await claim(session, self._work.keys(), self._id)
        if job is None:
            return False
        running = self._running[job.id] = _Running(JobContext(job, self._db, self._redis))
        with logs.about(run=job.run_id):
            running.task = asyncio.create_task(self._run_job(running))
        return True

    async def _beat(self) -> None:
        """Show that we are alive, find out which jobs should stop, and report jobs of dead workers."""
        async with self._db.begin() as session:
            ours = await session.execute(
                update(Job)
                .where(Job.id.in_(self._running), Job.claimed_by == self._id, Job.status == JobStatus.running)
                .values(heartbeat_at=func.now())
                .returning(Job.id, Job.run_id)
            )
            run_ids = {job_id: run_id for job_id, run_id in ours}
            cancelled = set(
                await session.scalars(
                    select(Run.id).where(Run.id.in_(run_ids.values()), Run.cancel_requested_at.is_not(None))
                )
            )
        for job_id, running in list(self._running.items()):
            if job_id not in run_ids:
                running.stop("lost")
            elif run_ids[job_id] in cancelled:
                running.stop("user")
            if running.reason and time.monotonic() - running.stopped_at > self._t.cancel_grace_s:
                assert running.task
                running.task.cancel()
        await self._report_lost_jobs()
        if self._alive_file:
            self._alive_file.touch()

    async def _report_lost_jobs(self) -> None:
        silent = (
            Job.status == JobStatus.running,
            Job.kind.in_(self._work),
            Job.heartbeat_at < func.now() - timedelta(seconds=self._t.lost_after_s),
        )
        async with self._db.session() as session:
            found = (await session.execute(select(Job.id, Job.run_id).where(*silent))).all()
        for job_id, run_id in found:
            async with self._db.begin() as session:
                await lock_run(session, run_id)
                job = await session.scalar(select(Job).where(Job.id == job_id, *silent).with_for_update())
                if job is None:
                    continue  # another worker was faster
                logger.warning("Run #%s: job %s lost its worker %s", run_id, job_id, job.claimed_by)
                job.status, job.error = JobStatus.lost, "The worker stopped unexpectedly"
                await self._work[job.kind].on_failure(session, job, job.error)

    async def _run_job(self, running: _Running) -> None:
        job, work = running.ctx.job, self._work[running.ctx.job.kind]
        status, error = JobStatus.done, None
        logger.info("Run #%s: job %s started", job.run_id, job.id)
        try:
            await work.handle(running.ctx)
        except (JobCancelled, cam.Cancelled, asyncio.CancelledError):
            if running.reason == "user":
                status = JobStatus.cancelled
            else:
                status, error = JobStatus.failed, "The worker was restarted while this was running"
        except (AppError, cam.CamError) as exc:
            status, error = JobStatus.failed, str(exc)
        except Exception:
            logger.exception("Run #%s: job %s failed", job.run_id, job.id)
            status, error = JobStatus.failed, "Something went wrong. The details are in the worker log."
        try:
            await self._finish(job, work, status, error)
        except Exception:
            # Without a heartbeat the job is soon reported as lost, which also ends the run.
            logger.exception("Run #%s: could not save the end of job %s", job.run_id, job.id)
        finally:
            del self._running[job.id]

    async def _finish(self, job: Job, work: Work, status: JobStatus, error: str | None) -> None:
        async with self._db.begin() as session:
            await lock_run(session, job.run_id)
            still_ours = await session.scalar(
                update(Job)
                .where(Job.id == job.id, Job.claimed_by == self._id, Job.status == JobStatus.running)
                .values(status=status, error=error)
                .returning(Job.id)
            )
            if still_ours is None:
                logger.warning("Run #%s: job %s was already given up", job.run_id, job.id)
            elif status == JobStatus.cancelled:
                await work.on_cancel(session, job)
            elif status == JobStatus.failed:
                await work.on_failure(session, job, error or "")
        logger.info("Run #%s: job %s is %s", job.run_id, job.id, status)

    async def _shut_down(self) -> None:
        tasks = [r.task for r in self._running.values() if r.task]
        for running in self._running.values():
            running.stop("shutdown")
        if tasks:
            _, slow = await asyncio.wait(tasks, timeout=self._t.shutdown_grace_s)
            for task in slow:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        logger.info("Worker %s stopped", self._id)


async def main(kind: JobKind) -> None:
    settings = get_settings()
    logs.setup(settings.log_format)
    forget_secrets()
    stop = asyncio.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        try:
            asyncio.get_running_loop().add_signal_handler(name, stop.set)
        except NotImplementedError:
            pass  # Windows, where workers only run for a quick try
    concurrency = settings.execute_concurrency if kind == JobKind.execute else settings.generate_concurrency
    db = Database(settings.database_url.get_secret_value())
    redis = Redis.from_url(settings.redis_url.get_secret_value(), decode_responses=True)
    alive_file = Path(tempfile.gettempdir()) / "worker-alive"  # Docker's health check looks at its age
    try:
        async with (
            httpx.AsyncClient(timeout=10) as http,
            httpx.AsyncClient(verify=settings.gitlab_verify(), timeout=30) as gitlab_http,
        ):
            host = settings.gitlab(gitlab_http)
            if kind == JobKind.execute:
                work: dict[JobKind, Work] = {kind: Work(Executor(settings, db, redis, host, http).handle)}
                await asyncio.gather(
                    run_worker(db, redis, work, concurrency, stop, alive_file=alive_file),
                    retention.serve(  # here, because this worker has written the reports
                        db, settings.artifacts_dir, stop, artifact_days=settings.artifact_retention_days
                    ),
                )
            else:
                async with running_cam(settings) as secrets, cam.Runtime(secrets=secrets) as runtime:
                    work = {kind: Generator(settings, db, redis, host, http, runtime).work}
                    await asyncio.gather(
                        run_worker(db, redis, work, concurrency, stop, alive_file=alive_file),
                        discovery.serve(db, redis, secrets, stop),
                        poller.serve(db, redis, host, stop, settings.gitlab_poll_interval_s),
                    )
    finally:
        await redis.aclose()
        await db.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("kind", choices=list(JobKind), type=JobKind)
    asyncio.run(main(parser.parse_args().kind))
