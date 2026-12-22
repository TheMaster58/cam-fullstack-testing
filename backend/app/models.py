"""All tables of this app. CAM's tables (cam_*) are in cam.models."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

import cam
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
    # Notifications are the events of their runs. This is the newest one they have seen.
    notifications_seen_id: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))


class AuditEntry(Base):
    """A change of the configuration, a secret or a role."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    user_login: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    details: Mapped[str] = mapped_column(Text, server_default="")


class ServiceKind(StrEnum):
    api = "api"
    web = "web"


class AuthType(StrEnum):
    none = "none"
    client_credentials = "client_credentials"  # auth_secret: the client secret
    static_bearer = "static_bearer"  # auth_secret: the token
    ui_login = "ui_login"  # with the variables UI_USER and UI_PASSWORD


class Environment(IdMixin, TimestampMixin, Base):
    """Where tests run: dev, qa, uat, ..."""

    __tablename__ = "environments"

    slug: Mapped[str] = mapped_column(String(63), unique=True)
    name: Mapped[str] = mapped_column(Text)
    sort_order: Mapped[int] = mapped_column(Integer)
    is_production: Mapped[bool] = mapped_column(server_default=text("false"))
    color: Mapped[str] = mapped_column(String(32), server_default="gray")


class Product(IdMixin, TimestampMixin, Base):
    __tablename__ = "products"

    slug: Mapped[str] = mapped_column(String(63), unique=True)  # its folder in the test repository
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, server_default="")


class Service(IdMixin, TimestampMixin, Base):
    """Something a product's tests talk to. Its name is used in the tests: `"orders-api"`."""

    __tablename__ = "services"
    __table_args__ = (UniqueConstraint("product_id", "name"),)

    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"))
    name: Mapped[str] = mapped_column(String(63))
    kind: Mapped[ServiceKind] = mapped_column(text_enum(ServiceKind, "kind"))


class ServiceEnvironment(IdMixin, TimestampMixin, Base):
    """How to reach a service in one environment."""

    __tablename__ = "service_environments"
    __table_args__ = (UniqueConstraint("service_id", "environment_id"),)

    service_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("services.id", ondelete="CASCADE"))
    environment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("environments.id"), index=True)
    base_url: Mapped[str] = mapped_column(Text)
    auth_type: Mapped[AuthType] = mapped_column(
        text_enum(AuthType, "auth_type"), server_default=AuthType.none.value
    )
    token_url: Mapped[str | None] = mapped_column(Text)
    client_id: Mapped[str | None] = mapped_column(Text)
    auth_secret: Mapped[str | None] = mapped_column(ForeignKey(cam.models.Secret.name), index=True)
    scope: Mapped[str | None] = mapped_column(Text)
    token_ttl_override_s: Mapped[int | None] = mapped_column(Integer)
    env: Mapped[dict[str, str]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    enabled: Mapped[bool] = mapped_column(server_default=text("true"))


class JobKind(StrEnum):
    """Also the kinds of runs: a run is worked on by jobs of its own kind."""

    generate = "generate"  # agents write tests
    execute = "execute"  # Playwright runs tests


class SuiteKind(StrEnum):
    api = "api"
    ui = "ui"
    mixed = "mixed"


class TestSuite(IdMixin, TimestampMixin, Base):
    """Which of a product's scenarios are run together."""

    __test__ = False  # for pytest
    __tablename__ = "test_suites"
    __table_args__ = (UniqueConstraint("product_id", "name"),)

    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"))
    name: Mapped[str] = mapped_column(Text)
    kind: Mapped[SuiteKind] = mapped_column(text_enum(SuiteKind, "kind"))
    tag_expression: Mapped[str] = mapped_column(Text, server_default="")
    default_environment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("environments.id"), index=True
    )
    destructive: Mapped[bool] = mapped_column(server_default=text("false"))  # not in production
    pipeline_id: Mapped[uuid.UUID | None] = mapped_column(  # the agents that write its tests
        ForeignKey(cam.models.Pipeline.id), index=True
    )
    spec: Mapped[str] = mapped_column(Text, server_default="")  # what they should test
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), index=True)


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
    waiting = "waiting"  # for the steps before it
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
    suite_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("test_suites.id"), index=True)
    environment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("environments.id"), index=True)
    pipeline_id: Mapped[uuid.UUID | None] = mapped_column(  # generate
        ForeignKey(cam.models.Pipeline.id, ondelete="SET NULL"), index=True
    )
    input: Mapped[str | None] = mapped_column(Text)  # generate: what the agents were asked to do
    current_position: Mapped[int | None] = mapped_column(Integer)  # generate
    runs_path: Mapped[str | None] = mapped_column(Text)  # generate: its folder in the test repository
    ref: Mapped[str | None] = mapped_column(Text)  # what was asked for, such as a branch
    commit_sha: Mapped[str | None] = mapped_column(String(40))  # what it was at that time
    totals: Mapped[dict[str, int] | None] = mapped_column(JSONB)  # execute: ResultStatus -> number
    triggered_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), index=True)
    error: Mapped[str | None] = mapped_column(Text)
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ResultStatus(StrEnum):
    passed = "passed"
    failed = "failed"
    flaky = "flaky"  # passed when it was repeated
    skipped = "skipped"
    not_run = "not_run"  # the run was stopped before


class TestResult(IdMixin, Base):
    """One scenario of an execute run."""

    __test__ = False  # for pytest
    __tablename__ = "test_results"
    __table_args__ = (Index(None, "feature_path", "scenario_name"),)

    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    project: Mapped[str] = mapped_column(Text)
    feature_path: Mapped[str] = mapped_column(Text)
    feature_name: Mapped[str] = mapped_column(Text)
    scenario_name: Mapped[str] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(JSONB)
    status: Mapped[ResultStatus] = mapped_column(text_enum(ResultStatus, "status"))
    duration_ms: Mapped[int] = mapped_column(Integer)
    retries: Mapped[int] = mapped_column(Integer)
    failed_step: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    attachments: Mapped[list[dict[str, str]]] = mapped_column(JSONB)


class ReviewedVia(StrEnum):
    app = "app"
    gitlab = "gitlab"


class RunStep(IdMixin, TimestampMixin, Base):
    """One agent of a generate run.

    Steps without approval share the job, the branch and the merge request of the next step with approval.
    """

    __tablename__ = "run_steps"
    __table_args__ = (UniqueConstraint("run_id", "position"),)

    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    agent_name: Mapped[str] = mapped_column(Text)
    step_name: Mapped[str] = mapped_column(Text, server_default="")
    requires_approval: Mapped[bool] = mapped_column(server_default=text("true"))
    attempt: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    status: Mapped[StepStatus] = mapped_column(
        text_enum(StepStatus, "status"), server_default=StepStatus.queued.value
    )
    error: Mapped[str | None] = mapped_column(Text)
    triggered_by: Mapped[uuid.UUID | None] = mapped_column(  # this attempt; Copilot runs as this user
        ForeignKey("users.id"), index=True
    )
    feedback: Mapped[str | None] = mapped_column(Text)  # what this attempt should do better
    fresh: Mapped[bool] = mapped_column(server_default=text("false"))  # this attempt starts from main
    branch: Mapped[str | None] = mapped_column(Text, index=True)
    mr_iid: Mapped[int | None] = mapped_column(Integer)
    mr_url: Mapped[str | None] = mapped_column(Text)
    head_sha: Mapped[str | None] = mapped_column(String(40))  # what the agent has pushed
    merge_sha: Mapped[str | None] = mapped_column(String(40))
    output_md: Mapped[str | None] = mapped_column(Text)
    prompt_version_ids: Mapped[dict[str, str] | None] = mapped_column(JSONB)  # agent -> version
    changed_files: Mapped[dict[str, str] | None] = mapped_column(JSONB)  # path -> added, modified, deleted
    reviewed_by: Mapped[str | None] = mapped_column(Text)  # GitHub login, or GitLab name
    reviewed_via: Mapped[ReviewedVia | None] = mapped_column(text_enum(ReviewedVia, "reviewed_via"))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# Whoever has started the run is told about these
NOTIFYING_EVENTS = ("run.awaiting_review", "run.failed", "run.error", "run.passed", "run.completed")


class RunEvent(Base):
    __tablename__ = "run_events"
    __table_args__ = (
        Index(None, "run_id", "id"),
        Index(
            "ix_run_events_notifying",
            "run_id",
            "id",
            postgresql_where=text(f"type IN {NOTIFYING_EVENTS}"),
        ),
    )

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
