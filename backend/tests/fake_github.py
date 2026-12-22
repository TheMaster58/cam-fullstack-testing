"""The four GitHub endpoints that a login uses."""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx

TOKEN = "gho_the-users-token"


class FakeGitHub:
    def __init__(self) -> None:
        self.user = {"id": 7, "login": "grace", "name": "Grace", "avatar_url": "https://avatars.example/7"}
        self.membership = httpx.Response(200, json={"state": "active"})
        self.down = False
        self.codes = {"good-code"}
        self.paths: list[str] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.paths.append(request.url.path)
        if self.down:
            raise httpx.ConnectTimeout("no answer", request=request)
        if request.url.path == "/login/oauth/access_token":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            assert form["client_id"] == "client-id" and form["client_secret"] == "client-secret"
            if form["code"] not in self.codes:
                return httpx.Response(200, json={"error": "bad_verification_code"})  # yes, status 200
            return httpx.Response(200, json={"access_token": TOKEN, "token_type": "bearer"})
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        if request.url.path == "/user":
            return httpx.Response(200, json=self.user)
        if request.url.path == "/user/memberships/orgs/acme":
            return self.membership
        raise AssertionError(f"unexpected request: {request.url}")
