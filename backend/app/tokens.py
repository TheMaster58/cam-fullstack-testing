"""Tokens for the services under test."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import httpx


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
