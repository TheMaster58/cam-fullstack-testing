import pytest
from cryptography.fernet import Fernet

from app.config import SettingsError, load_settings

VALID = {
    "DATABASE_URL": "postgresql+asyncpg://user:hunter2@localhost/db",
    "REDIS_URL": "redis://:hunter3@localhost:6379/0",
    "CAM_SECRET_KEY": Fernet.generate_key().decode(),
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
