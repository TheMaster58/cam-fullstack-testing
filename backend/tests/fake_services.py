"""An API under test (https://orders.qa) and the server that gives out its tokens (https://login.qa)."""

from __future__ import annotations

import ssl
from urllib.parse import parse_qs

import httpx

CLIENT_SECRET = "client-secret-7f3a"
TOKEN = "service-token-91bc"


class FakeServices:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status = 200

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        match request.url.host:
            case "login.qa":
                form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
                assert form["grant_type"] == "client_credentials"
                if form["client_secret"] != CLIENT_SECRET:
                    text = f"bad secret {form['client_secret']}"
                    return httpx.Response(401, json={"error": "invalid_client", "error_description": text})
                return httpx.Response(200, json={"access_token": TOKEN, "expires_in": 3600})
            case "broken-login.qa":
                return httpx.Response(200, text="<html>Welcome</html>")
            case "orders.qa":
                if request.headers.get("Authorization") != f"Bearer {TOKEN}":
                    return httpx.Response(401, text="who are you?")
                return httpx.Response(self.status, text="internal details")
            case "shop.qa":
                return httpx.Response(302, headers={"Location": "https://elsewhere.example/login"})
            case "slow.qa":
                raise httpx.ReadTimeout("", request=request)
            case "gone.qa":
                raise httpx.ConnectError("[Errno 11001] getaddrinfo failed", request=request)
            case "self-signed.qa":
                error = httpx.ConnectError("certificate verify failed", request=request)
                error.__cause__ = ssl.SSLCertVerificationError("self-signed certificate")
                raise error
        raise AssertionError(f"unexpected request: {request.url}")
