import os

import pytest
from cryptography.fernet import Fernet

from app.config import SettingsError, forget_secrets, load_settings

VALID = {
    "DATABASE_URL": "postgresql+asyncpg://user:hunter2@localhost/db",
    "REDIS_URL": "redis://:hunter3@localhost:6379/0",
    "CAM_SECRET_KEY": Fernet.generate_key().decode(),
    "GITHUB_CLIENT_ID": "id",
    "GITHUB_CLIENT_SECRET": "hunter4",
    "GITHUB_OAUTH_CALLBACK_URL": "https://app.example/api/auth/callback",
    "FRONTEND_ORIGIN": "https://app.example",
    "ADMIN_GITHUB_LOGINS": "Ada, grace",
}


@pytest.fixture(autouse=True)
def environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in VALID.items():
        monkeypatch.setenv(name, value)


def test_reads_the_environment() -> None:
    settings = load_settings(env_file=None)
    assert settings.database_url.get_secret_value() == VALID["DATABASE_URL"]


@pytest.mark.parametrize("name", list(VALID))
def test_a_missing_setting_is_named(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.delenv(name)
    with pytest.raises(SettingsError, match=f"{name} is missing"):
        load_settings(env_file=None)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("DATABASE_URL", "postgresql://user:hunter2@localhost/db"),
        ("CAM_SECRET_KEY", "hunter2-is-not-a-key"),
        ("FRONTEND_ORIGIN", "https://app.example/hunter2"),
        ("ADMIN_GITHUB_LOGINS", " , "),
    ],
)
def test_an_invalid_setting_is_named_without_its_value(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(SettingsError, match=name) as caught:
        load_settings(env_file=None)
    assert "hunter2" not in str(caught.value)
    assert caught.value.__cause__ is None and caught.value.__suppress_context__


def test_settings_do_not_show_their_values() -> None:
    assert "hunter" not in repr(load_settings(env_file=None))


def test_lists_and_empty_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALLOWED_GITHUB_ORG", "")
    settings = load_settings(env_file=None)
    assert settings.admin_github_logins == frozenset({"ada", "grace"})
    assert settings.allowed_github_org is None


def test_a_worker_forgets_its_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    """Copilot passes the whole environment on to every MCP server."""
    monkeypatch.setenv("TEST_DATABASE_URL", "postgresql+asyncpg://user:hunter5@localhost/test")
    monkeypatch.setenv("SOME_TOKEN", "hunter6")
    settings = load_settings(env_file=None)
    forget_secrets()
    assert not [name for name, value in os.environ.items() if "hunter" in value]
    assert VALID["CAM_SECRET_KEY"] not in os.environ.values()
    assert os.environ["PATH"]
    assert settings.github_client_secret.get_secret_value() == "hunter4"
