"""Settings from the environment or backend/.env. No other module reads the environment."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import cam
from pydantic import SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(__file__).parent.parent / ".env"


class SettingsError(Exception):
    """Names the settings that are missing or wrong, never their values."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore", hide_input_in_errors=True)

    database_url: SecretStr
    redis_url: SecretStr
    cam_secret_key: SecretStr  # one or more Fernet keys, newest first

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


@lru_cache
def get_settings() -> Settings:
    return load_settings()
