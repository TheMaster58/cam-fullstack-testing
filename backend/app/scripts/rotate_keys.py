"""Encrypt all secrets and users' GitHub tokens with the first key in CAM_SECRET_KEY:

uv run python -m app.scripts.rotate_keys

Before it: put a new key in front of the old one and restart everything. After it: remove the old key.
"""

from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass

import cam
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.crypto import TokenCipher
from app.config import get_settings
from app.db import Database
from app.models import User


@dataclass(frozen=True)
class Rotated:
    secrets: int
    tokens: int
    unreadable: list[str]  # logins of users whose key was already gone. They have to sign in again.


async def rotate(session: AsyncSession, keys: str) -> Rotated:
    """Changes nothing if a secret cannot be read: then a key is missing."""
    secrets = await cam.secrets.rotate(session, cam.DbSecretBackend(keys))
    cipher, tokens, unreadable = TokenCipher(keys), 0, []
    users = await session.scalars(
        select(User).where(User.token_ciphertext.is_not(None)).order_by(User.login).with_for_update()
    )
    for user in users:
        token = cipher.decrypt(user.token_ciphertext or "")
        user.token_ciphertext = cipher.encrypt(token) if token else None
        if token:
            tokens += 1
        else:
            unreadable.append(user.login)
    return Rotated(secrets, tokens, unreadable)


async def main() -> None:
    settings = get_settings()
    db = Database(settings.database_url.get_secret_value())
    try:
        async with db.begin() as session:
            result = await rotate(session, settings.cam_secret_key.get_secret_value())
    except cam.SecretError as exc:
        sys.exit(f"Nothing was changed. {exc}")
    finally:
        await db.dispose()
    print(f"{result.secrets} secrets and {result.tokens} user tokens now use the first key.")
    if result.unreadable:
        print(f"These users have to sign in again: {', '.join(result.unreadable)}")
    print("Remove the old keys from CAM_SECRET_KEY and restart the app and its workers.")


if __name__ == "__main__":
    asyncio.run(main())
