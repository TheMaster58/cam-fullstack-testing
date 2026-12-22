from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

import httpx
from pydantic import BaseModel, ValidationError

SCOPES = "read:user user:email read:org"  # confirmed to be enough for Copilot sessions


class LoginError(Exception):
    """`code` is shown by the login page: expired, denied, not_member, approval_needed, github_unavailable."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class GitHubUser(BaseModel):
    id: int
    login: str
    name: str | None = None
    avatar_url: str | None = None


class GitHubOAuth:
    def __init__(
        self, http: httpx.AsyncClient, client_id: str, client_secret: str, callback_url: str
    ) -> None:
        self._http, self._id, self._secret, self._callback = http, client_id, client_secret, callback_url

    def authorize_url(self, state: str) -> str:
        query = {"client_id": self._id, "redirect_uri": self._callback, "scope": SCOPES, "state": state}
        return f"https://github.com/login/oauth/authorize?{urlencode(query)}"

    async def exchange(self, code: str) -> str:
        """The user's token for the code that GitHub sent back."""
        response = await self._send(
            "POST",
            "https://github.com/login/oauth/access_token",
            data={
                "client_id": self._id,
                "client_secret": self._secret,
                "code": code,
                "redirect_uri": self._callback,
            },
        )
        body = _json(response)
        if body.get("error") == "bad_verification_code":
            raise LoginError("expired")
        token = body.get("access_token")
        if not isinstance(token, str):  # e.g. incorrect_client_credentials
            raise LoginError("github_unavailable") from RuntimeError(f"GitHub: {body.get('error')}")
        return token

    async def user(self, token: str) -> GitHubUser:
        response = await self._send("GET", "https://api.github.com/user", token)
        try:
            return GitHubUser.model_validate(_json(response))
        except ValidationError as exc:
            raise LoginError("github_unavailable") from exc

    async def check_member(self, token: str, org: str) -> None:
        """Raises LoginError unless the token's user is an active member."""
        url = f"https://api.github.com/user/memberships/orgs/{org}"
        response = await self._send("GET", url, token, expected=(200, 403, 404))
        if response.status_code == 403:
            raise LoginError("approval_needed")  # the organization has not approved the OAuth app
        if response.status_code == 404 or _json(response).get("state") != "active":
            raise LoginError("not_member")

    async def _send(
        self,
        method: str,
        url: str,
        token: str | None = None,
        *,
        data: dict[str, str] | None = None,
        expected: tuple[int, ...] = (200,),
    ) -> httpx.Response:
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            response = await self._http.request(method, url, headers=headers, data=data)
        except httpx.HTTPError as exc:
            raise LoginError("github_unavailable") from exc
        if response.status_code not in expected:
            raise LoginError("github_unavailable") from RuntimeError(f"GitHub: HTTP {response.status_code}")
        return response


def _json(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise LoginError("github_unavailable")
    return body
