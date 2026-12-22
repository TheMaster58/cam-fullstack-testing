"""Tokens for the services under test, and the keys with which test runs may ask for them."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from uuid import UUID

import cam
import httpx
from redis.asyncio import Redis
from redis.exceptions import LockNotOwnedError
from sqlalchemy import select

from app.auth.crypto import TokenCipher
from app.db import Database
from app.environments import ResolvedService
from app.errors import AppError
from app.models import AuthType, ServiceEnvironment

logger = logging.getLogger(__name__)

_FETCH_S = 20
_UNKNOWN_LIFETIME_S = 300


@dataclass(frozen=True)
class ClientCredentials:
    token_url: str
    client_id: str
    client_secret: str = field(repr=False)
    scope: str | None = None


@dataclass(frozen=True)
class Token:
    value: str = field(repr=False)
    expires_in: int | None  # seconds; None: the server did not say


class TokenError(Exception):
    """Why there is no token. Never contains the client secret or the server's own words."""


async def fetch_token(http: httpx.AsyncClient, login: ClientCredentials) -> Token:
    form = {
        "grant_type": "client_credentials",
        "client_id": login.client_id,
        "client_secret": login.client_secret,
    }
    if login.scope:
        form["scope"] = login.scope
    try:
        response = await http.post(login.token_url, data=form, headers={"Accept": "application/json"})
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise TokenError("the login server cannot be reached") from exc
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        body = {}
    if response.status_code != 200:
        # The error code comes from a fixed list (RFC 6749). The description may repeat what we sent.
        code = body.get("error")
        known = isinstance(code, str) and re.fullmatch(r"[a-z_]{1,40}", code)
        answer = f"said {code}" if known else "refused"
        raise TokenError(f"the login server {answer} (status {response.status_code})")
    token, expires_in = body.get("access_token"), body.get("expires_in")
    if not isinstance(token, str) or not token:
        raise TokenError("the login server's answer contains none")
    try:
        return Token(token, int(expires_in) if expires_in is not None else None)
    except (TypeError, ValueError):
        return Token(token, None)


@dataclass(frozen=True)
class _Source:
    """How to get a token, read from the database."""

    login: ClientCredentials
    lifetime_s: int | None
    key: str  # in Redis; other settings or another secret lead to another key


class Tokens:
    """Shares one token per service and environment between all runs and processes, through Redis."""

    def __init__(
        self,
        db: Database,
        redis: Redis,
        secret_backend: cam.SecretBackend,
        cipher: TokenCipher,
        http: httpx.AsyncClient,
        *,
        refresh_pause_s: float = 5,
        lock_s: float = 30,
    ) -> None:
        self._db, self._redis, self._http = db, redis, http
        self._secrets, self._cipher = secret_backend, cipher
        self._pause_s, self._lock_s = refresh_pause_s, lock_s

    async def get(self, service_env_id: UUID, *, refresh: bool = False) -> str | None:
        """None if the service needs no token.

        `refresh` is for when the service has refused the token. If somebody else has just refreshed it,
        their new token is returned, so that many tests with this problem cause a single request.
        """
        source = await self._source(service_env_id)
        if not isinstance(source, _Source):
            return source
        max_age_s = self._pause_s if refresh else None
        lock = self._redis.lock(f"lock:{source.key}", timeout=self._lock_s)
        # The lock of a dead process ends after `lock_s`.
        until = time.monotonic() + self._lock_s * 2
        while True:
            if token := await self._answer(source, max_age_s):
                return token
            if await lock.acquire(blocking=False):
                break
            if time.monotonic() > until:
                raise AppError(503, "no_token", "too many tests are waiting for the login server")
            await asyncio.sleep(0.05)
        try:
            # Somebody else may have finished between the two steps above.
            return await self._answer(source, max_age_s) or await self._fetch(source)
        finally:
            try:
                await lock.release()
            except LockNotOwnedError:
                logger.warning("The login server took longer than %s s", self._lock_s)

    async def _answer(self, source: _Source, max_age_s: float | None) -> str | None:
        """What another process has found out: a token, or that there is none for now."""
        if token := await self._cached(source, max_age_s):
            return token
        if reason := await self._redis.get(f"{source.key}:failed"):
            raise AppError(502, "no_token", str(reason))
        return None

    async def known(self, service_env_id: UUID) -> str | None:
        """The shared token, if there is one now. Never asks the login server."""
        source = await self._source(service_env_id)
        return await self._cached(source, None) if isinstance(source, _Source) else None

    async def known_for(self, services: Iterable[ResolvedService]) -> list[str]:
        """The shared tokens of these services, to remove them from texts."""
        ids = [s.service_env_id for s in services if s.auth_type == AuthType.client_credentials]
        return [token for id in ids if id and (token := await self.known(id))]

    async def _source(self, service_env_id: UUID) -> _Source | str | None:
        async with self._db.session() as session:
            row = await session.get(ServiceEnvironment, service_env_id)
            if row is None:
                raise AppError(404, "not_found", "the service is not set up for this environment")
            if not row.enabled:
                raise AppError(422, "switched_off", "the service is switched off for this environment")
            if row.auth_type not in (AuthType.client_credentials, AuthType.static_bearer):
                return None
            assert row.auth_secret
            value = await self._secrets.get(session, row.auth_secret)
            if row.auth_type == AuthType.static_bearer:
                return value
            model = cam.models.Secret
            changed = await session.scalar(select(model.updated_at).where(model.name == row.auth_secret))
        login = ClientCredentials(row.token_url or "", row.client_id or "", value, row.scope)
        parts = [login.token_url, login.client_id, login.scope, row.token_ttl_override_s]
        parts += [row.auth_secret, str(changed)]
        version = hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:16]
        return _Source(login, row.token_ttl_override_s, f"token:{service_env_id}:{version}")

    async def _cached(self, source: _Source, max_age_s: float | None) -> str | None:
        stored = await self._redis.get(source.key)
        text = self._cipher.decrypt(str(stored)) if stored else None
        if text is None:
            return None
        entry = json.loads(text)
        if max_age_s is not None and time.time() - entry["fetched_at"] > max_age_s:
            return None
        return str(entry["token"])

    async def _fetch(self, source: _Source) -> str:
        try:
            async with asyncio.timeout(_FETCH_S):
                token = await fetch_token(self._http, source.login)
        except (TokenError, TimeoutError) as exc:
            reason = str(exc) or "the login server took too long"
            # Everybody who is waiting now gets this answer, instead of trying one after another.
            await self._redis.set(f"{source.key}:failed", reason, px=int(self._pause_s * 1000))
            raise AppError(502, "no_token", reason) from None
        lifetime = source.lifetime_s or token.expires_in
        if lifetime is None:
            lifetime = _UNKNOWN_LIFETIME_S
        # A test needs some time to use it.
        keep_s = lifetime - min(60, (lifetime + 1) // 2)
        if keep_s > 0:
            entry = json.dumps({"token": token.value, "fetched_at": time.time()})
            await self._redis.set(source.key, self._cipher.encrypt(entry), ex=keep_s)
        return token.value


@dataclass(frozen=True)
class RunScope:
    product_id: UUID
    environment_id: UUID


class RunKeys:
    """While a run is active, its tests may get tokens for the run's product and environment."""

    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def create(self, run_id: int, product_id: UUID, environment_id: UUID, *, ttl_s: int) -> str:
        key = secrets.token_urlsafe(32)
        entry = {"hash": _hash(key), "product": str(product_id), "environment": str(environment_id)}
        await self._redis.set(f"run-key:{run_id}", json.dumps(entry), ex=ttl_s)
        return key

    async def check(self, run_id: int, key: str) -> RunScope | None:
        """None if the key is not for this run, or the run has ended."""
        stored = await self._redis.get(f"run-key:{run_id}")
        entry = json.loads(stored) if stored else None
        if entry is None or not hmac.compare_digest(entry["hash"], _hash(key)):
            return None
        return RunScope(UUID(entry["product"]), UUID(entry["environment"]))

    async def revoke(self, run_id: int) -> None:
        await self._redis.delete(f"run-key:{run_id}")


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()
