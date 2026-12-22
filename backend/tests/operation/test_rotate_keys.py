from __future__ import annotations

from typing import Any

import cam
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from app.auth.crypto import TokenCipher
from app.models import User
from app.scripts.rotate_keys import rotate


async def _fill(app: Any, key: str) -> None:
    async with app.state.db.begin() as session:
        await cam.DbSecretBackend(key).set(session, "ORDERS_SECRET", "value", None)
        session.add(User(github_id=1, login="ada", token_ciphertext=TokenCipher(key).encrypt("gho_ada")))
        session.add(User(github_id=2, login="bob"))


async def test_the_old_key_is_not_needed_any_more(app: Any) -> None:
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    await _fill(app, old)
    async with app.state.db.begin() as session:
        result = await rotate(session, f"{new},{old}")
    assert (result.secrets, result.tokens, result.unreadable) == (1, 1, [])
    async with app.state.db.session() as session:
        assert await cam.DbSecretBackend(new).get(session, "ORDERS_SECRET") == "value"
        ada = await session.scalar(select(User).where(User.login == "ada"))
    assert TokenCipher(new).decrypt(ada.token_ciphertext) == "gho_ada"


async def test_tokens_that_cannot_be_read_are_removed(app: Any) -> None:
    """Their users have to sign in again anyway."""
    lost, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    async with app.state.db.begin() as session:
        session.add(User(github_id=1, login="ada", token_ciphertext=TokenCipher(lost).encrypt("gho_ada")))
    async with app.state.db.begin() as session:
        result = await rotate(session, new)
    assert (result.tokens, result.unreadable) == (0, ["ada"])
    async with app.state.db.session() as session:
        assert await session.scalar(select(User.token_ciphertext)) is None


async def test_nothing_changes_if_a_secret_cannot_be_read(app: Any) -> None:
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    await _fill(app, old)
    with pytest.raises(cam.SecretError):
        async with app.state.db.begin() as session:
            await rotate(session, new)
    async with app.state.db.session() as session:
        assert await cam.DbSecretBackend(old).get(session, "ORDERS_SECRET") == "value"
        token = await session.scalar(select(User.token_ciphertext).where(User.login == "ada"))
    assert TokenCipher(old).decrypt(token) == "gho_ada"
