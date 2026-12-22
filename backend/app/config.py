"""Settings from the environment or backend/.env. No other module reads the environment."""

from __future__ import annotations

import os
import re
import ssl
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal, Self
from urllib.parse import urlsplit

import cam
import httpx
from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.git_host.gitlab import GitLabHost
from app.git_host.repo import Identity

ENV_FILE = Path(__file__).parent.parent / ".env"


class SettingsError(Exception):
    """Names the settings that are missing or wrong, never their values."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore", hide_input_in_errors=True)

    database_url: SecretStr
    redis_url: SecretStr
    cam_secret_key: SecretStr  # one or more Fernet keys, newest first

    github_client_id: str
    github_client_secret: SecretStr
    github_oauth_callback_url: str
    frontend_origin: str
    admin_github_logins: Annotated[frozenset[str], NoDecode]  # lower case
    allowed_github_org: str | None = None  # None: only admins can sign in

    # Without GitLab the app starts, but it cannot open or run tests.
    gitlab_url: str | None = None
    gitlab_project: str | None = None  # path, such as qa/cam-fullstack-testing-artifacts
    gitlab_token: SecretStr | None = None
    gitlab_webhook_secret: SecretStr | None = None
    gitlab_webhook_url: str | None = None  # how GitLab reaches us; None: only polling
    gitlab_poll_interval_s: int = Field(60, ge=1)
    gitlab_default_branch: str = "main"
    gitlab_ca_bundle: str | None = None  # file with the company's certificate authority
    git_bot_name: str = "CAM Fullstack Testing Bot"
    git_bot_email: str = "cam-fullstack-testing-bot@noreply.local"

    execute_concurrency: int = Field(2, ge=1)  # jobs at the same time, per worker
    generate_concurrency: int = Field(2, ge=1)
    execute_timeout_s: int = Field(1800, ge=1)
    max_active_runs_per_user: int = Field(10, ge=1)  # waiting or running; more are refused
    max_active_runs: int = Field(50, ge=1)
    artifact_retention_days: int = Field(30, ge=1)  # reports, traces and videos; results stay
    log_format: Literal["text", "json"] = "text"
    internal_api_url: str = "http://localhost:8000"  # how tests reach us to get tokens

    data_dir: Path = ENV_FILE.parents[1] / "data"  # local copies; every process has its own part
    artifacts_dir: Path = ENV_FILE.parents[1] / "data/artifacts"  # reports; shared by API and workers
    node_modules_dir: Path = ENV_FILE.parents[1] / "data/node_modules"

    @field_validator("database_url")
    @classmethod
    def _async_driver(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith("postgresql+asyncpg://"):
            raise ValueError("must start with postgresql+asyncpg://")
        return value

    @field_validator("cam_secret_key")
    @classmethod
    def _valid_key(cls, value: SecretStr) -> SecretStr:
        try:
            cam.DbSecretBackend(value.get_secret_value())
        except (cam.CamError, ValueError):
            raise ValueError("is not a valid Fernet key (see .env.example)") from None
        return value

    @field_validator("frontend_origin")
    @classmethod
    def _origin_only(cls, value: str) -> str:
        url = urlsplit(value)
        if url.scheme not in ("http", "https") or value != f"{url.scheme}://{url.netloc}":
            raise ValueError("must look like https://host or http://host:port, without a path")
        return value

    @field_validator("admin_github_logins", mode="before")
    @classmethod
    def _logins(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        logins = frozenset(login.strip().lower() for login in value.split(",") if login.strip())
        if not logins:
            raise ValueError("must name at least one GitHub user")
        return logins

    @field_validator(
        "allowed_github_org",
        "gitlab_url",
        "gitlab_project",
        "gitlab_token",
        "gitlab_webhook_secret",
        "gitlab_webhook_url",
        "gitlab_ca_bundle",
        mode="before",
    )
    @classmethod
    def _empty_is_none(cls, value: Any) -> Any:
        return value or None

    @model_validator(mode="after")
    def _complete_gitlab(self) -> Self:
        needed = ["gitlab_url", "gitlab_project", "gitlab_token"]
        missing = [name.upper() for name in needed if not getattr(self, name)]
        if missing and len(missing) < len(needed):
            raise ValueError(f"{', '.join(missing)} missing: GitLab needs all three")
        if self.gitlab_webhook_url and not self.gitlab_webhook_secret:
            raise ValueError("GITLAB_WEBHOOK_SECRET is missing, which GITLAB_WEBHOOK_URL needs")
        if self.gitlab_url:
            self.gitlab_url = self.gitlab_url.rstrip("/")
        return self

    @property
    def git_identity(self) -> Identity:
        return Identity(self.git_bot_name, self.git_bot_email)

    def gitlab_verify(self) -> ssl.SSLContext | bool:
        """For the HTTP client that is passed to `gitlab`."""
        return ssl.create_default_context(cafile=self.gitlab_ca_bundle) if self.gitlab_ca_bundle else True

    def gitlab(self, http: httpx.AsyncClient) -> GitLabHost | None:
        if not (self.gitlab_url and self.gitlab_project and self.gitlab_token):
            return None
        secret = self.gitlab_webhook_secret
        return GitLabHost(
            http,
            self.gitlab_url,
            self.gitlab_project,
            self.gitlab_token.get_secret_value(),
            webhook_secret=secret.get_secret_value() if secret else None,
            ca_bundle=self.gitlab_ca_bundle,
        )


def load_settings(env_file: Path | None = ENV_FILE) -> Settings:
    try:
        return Settings(_env_file=env_file)
    except ValidationError as exc:
        problems = [
            f"{'.'.join(map(str, e['loc'])).upper()} "
            + ("is missing" if e["type"] == "missing" else e["msg"].removeprefix("Value error, "))
            for e in exc.errors(include_input=False)
        ]
    raise SettingsError("; ".join(problem.strip() for problem in problems)) from None


def forget_secrets() -> None:
    """Remove everything secret from this process's environment, after the settings were read.

    Copilot passes its environment on to every MCP server.
    """
    secret = {name for name, field in Settings.model_fields.items() if "SecretStr" in str(field.annotation)}
    for name in list(os.environ):
        if name.lower() in secret or re.search(r"_(URL|KEY|SECRET|TOKEN|PASSWORD)$", name.upper()):
            del os.environ[name]


@lru_cache
def get_settings() -> Settings:
    return load_settings()
