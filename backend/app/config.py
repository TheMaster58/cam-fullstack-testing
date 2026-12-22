"""Settings from the environment or backend/.env. No other module reads the environment."""

from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlsplit

import cam
from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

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

    execute_concurrency: int = Field(2, ge=1)  # jobs at the same time, per worker
    generate_concurrency: int = Field(2, ge=1)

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

    @field_validator("allowed_github_org")
    @classmethod
    def _empty_is_none(cls, value: str | None) -> str | None:
        return value or None


def load_settings(env_file: Path | None = ENV_FILE) -> Settings:
    try:
        return Settings(_env_file=env_file)
    except ValidationError as exc:
        problems = [
            f"{'.'.join(map(str, e['loc'])).upper()} "
            + ("is missing" if e["type"] == "missing" else e["msg"].removeprefix("Value error, "))
            for e in exc.errors(include_input=False)
        ]
    raise SettingsError("; ".join(problems)) from None


def forget_secrets() -> None:
    """Remove everything secret from this process's environment, after the settings were read.

    Copilot passes its environment on to every MCP server.
    """
    secret = {name for name, field in Settings.model_fields.items() if field.annotation is SecretStr}
    for name in list(os.environ):
        if name.lower() in secret or re.search(r"_(URL|KEY|SECRET|TOKEN|PASSWORD)$", name.upper()):
            del os.environ[name]


@lru_cache
def get_settings() -> Settings:
    return load_settings()
