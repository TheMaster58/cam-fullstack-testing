"""All tables of this app. CAM's tables (cam_*) are in cam.models."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    DateTime,
    Enum,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class IdMixin:
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


def text_enum(enum: type[StrEnum], name: str) -> Enum:
    """Stored as text with a check constraint, which is easier to extend than a Postgres enum."""
    return Enum(
        enum,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=32,
        values_callable=lambda e: [member.value for member in e],
    )


class Role(StrEnum):
    viewer = "viewer"  # reads
    qa = "qa"  # also generates, reviews and runs tests
    admin = "admin"  # also configures everything

    def includes(self, other: Role) -> bool:
        order = list(Role)
        return order.index(self) >= order.index(other)


class User(IdMixin, TimestampMixin, Base):
    __tablename__ = "users"

    github_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    login: Mapped[str] = mapped_column(String(64))  # can change on GitHub; github_id cannot
    name: Mapped[str | None] = mapped_column(Text)
    avatar_url: Mapped[str | None] = mapped_column(Text)
    token_ciphertext: Mapped[str | None] = mapped_column(Text)
    role: Mapped[Role] = mapped_column(text_enum(Role, "role"), server_default=Role.viewer.value)
    gitlab_username: Mapped[str | None] = mapped_column(String(255))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class JobKind(StrEnum):
    """Also the kinds of runs: a run is worked on by jobs of its own kind."""

    generate = "generate"  # agents write tests
    execute = "execute"  # Playwright runs tests


class RunStatus(StrEnum):
    queued = "queued"
    running = "running"
    awaiting_review = "awaiting_review"
    passed = "passed"  # execute: all tests passed
    failed = "failed"  # execute: at least one test failed
    completed = "completed"  # generate: all steps merged
    rejected = "rejected"  # generate: a reviewer stopped it
    error = "error"  # it could not be carried out
    cancelled = "cancelled"

    @property
    def active(self) -> bool:
        return self in (RunStatus.queued, RunStatus.running, RunStatus.awaiting_review)


class StepStatus(StrEnum):
    queued = "queued"
    running = "running"
    in_review = "in_review"
    merged = "merged"
    failed = "failed"
    rejected = "rejected"
    cancelled = "cancelled"


class JobStatus(StrEnum):
    queued = "queued"
    running = "running"
    done = "done"
    failed = "failed"
    lost = "lost"  # its worker disappeared
    cancelled = "cancelled"


class Run(TimestampMixin, Base):
    __tablename__ = "runs"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)  # people see "run #142"
    kind: Mapped[JobKind] = mapped_column(text_enum(JobKind, "kind"))
    status: Mapped[RunStatus] = mapped_column(
        text_enum(RunStatus, "status"), server_default=RunStatus.queued.value, index=True
    )
    triggered_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), index=True)
    error: Mapped[str | None] = mapped_column(Text)
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RunStep(IdMixin, TimestampMixin, Base):
    """One agent of a generate run."""

    __tablename__ = "run_steps"
    __table_args__ = (UniqueConstraint("run_id", "position"),)

    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    agent_name: Mapped[str] = mapped_column(Text)
    attempt: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    status: Mapped[StepStatus] = mapped_column(
        text_enum(StepStatus, "status"), server_default=StepStatus.queued.value
    )
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RunEvent(Base):
    __tablename__ = "run_events"
    __table_args__ = (Index(None, "run_id", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    step_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("run_steps.id", ondelete="CASCADE"))
    type: Mapped[str] = mapped_column(Text)
    agent: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Job(IdMixin, Base):
    """Work for a worker. Created in the same transaction as the change that makes it necessary."""

    __tablename__ = "jobs"
    __table_args__ = (Index(None, "status", "created_at"),)

    kind: Mapped[JobKind] = mapped_column(text_enum(JobKind, "kind"))
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    step_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("run_steps.id", ondelete="CASCADE"))
    status: Mapped[JobStatus] = mapped_column(
        text_enum(JobStatus, "status"), server_default=JobStatus.queued.value
    )
    claimed_by: Mapped[str | None] = mapped_column(Text)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
