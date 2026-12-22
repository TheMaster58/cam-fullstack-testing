from __future__ import annotations

import hashlib
import json
import secrets
import time
from uuid import UUID

from redis.asyncio import Redis

SESSION_COOKIE = "cft_session"


class SessionStore:
    """Signed-in browsers. Redis holds only a hash of the cookie, so its contents cannot be used to sign in.

    A session ends after `idle_s` without a request, and after `max_s` in any case: only a new login
    checks again whether the user still belongs to the organization.
    """

    def __init__(self, redis: Redis, idle_s: int = 8 * 3600, max_s: int = 24 * 3600) -> None:
        self._redis, self._idle_s, self._max_s = redis, idle_s, max_s

    @staticmethod
    def key(sid: str) -> str:
        return f"session:{hashlib.sha256(sid.encode()).hexdigest()}"

    async def create(self, user_id: UUID | str) -> str:
        sid = secrets.token_urlsafe(32)
        value = json.dumps({"user": str(user_id), "until": time.time() + self._max_s})
        await self._redis.set(self.key(sid), value, ex=min(self._idle_s, self._max_s))
        return sid

    async def get(self, sid: str) -> UUID | None:
        raw = await self._redis.get(self.key(sid))
        if raw is None:
            return None
        session = json.loads(raw)
        left = int(session["until"] - time.time())
        if left <= 0:
            return None
        await self._redis.expire(self.key(sid), min(self._idle_s, left))
        return UUID(session["user"])

    async def delete(self, sid: str) -> None:
        await self._redis.delete(self.key(sid))
