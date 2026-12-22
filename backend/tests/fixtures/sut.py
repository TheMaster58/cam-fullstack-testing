"""A small service under test, with a website and the endpoint that gives tokens to test runs."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

RUN_KEY = "run-key-5e1f"
PASSWORD = "hunter2-secret"


class Sut:
    def __init__(self) -> None:
        self.url = ""
        self.token = "token-first-7a21"  # the one the API accepts
        self.given_token = self.token  # the one the token endpoint hands out until it is asked to refresh
        self.token_requests: list[str] = []
        self.logins = 0
        self.idp_requests = 0

    def services(self, **changes: Any) -> dict[str, Any]:
        return {
            "orders-api": {
                "kind": "api",
                "base_url": f"{self.url}/api",
                "auth_type": "client_credentials",
            },
            "web": {"kind": "web", "base_url": self.url, "auth_type": "ui_login"},
        } | changes


@contextmanager
def run_sut() -> Iterator[Sut]:
    sut = Sut()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self._route()

        do_POST = do_PUT = do_DELETE = do_GET

        def _route(self) -> None:
            url = urlsplit(self.path)
            text = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
            if url.path.startswith("/internal/"):
                self._token(url.path, url.query)
            elif url.path == "/idp/token":
                assert "client_secret=sut-secret" in text
                sut.idp_requests += 1
                self._json(200, {"access_token": sut.token, "expires_in": 3600})
            elif url.path.startswith("/api/"):
                self._api(url.path.removeprefix("/api"), url.query, text)
            else:
                self._web(url.path, text)

        def _token(self, path: str, query: str) -> None:
            if self.headers.get("X-Run-Key") != RUN_KEY:
                return self._json(403, {"error": {"code": "forbidden", "message": "Unknown run key"}})
            assert path == "/internal/runs/7/services/orders-api/token", path
            sut.token_requests.append(query)
            if "refresh=1" in query:
                sut.given_token = sut.token
            self._json(200, {"token": sut.given_token})

        def _api(self, path: str, query: str, text: str) -> None:
            authorization = self.headers.get("Authorization")
            if path == "/public":
                return self._json(200, {"authorization": authorization})
            if authorization != f"Bearer {sut.token}":
                return self._json(401, {"error": {"code": "UNAUTHORIZED"}})
            if path == "/text":
                return self._send(200, "text/plain", "just text")
            if path == "/leak":
                return self._json(500, {"debug": f"token was {sut.token}"})
            if path == "/orders" and self.command == "POST":
                body = json.loads(text)
                if body.get("quantity", 1) < 1:
                    return self._json(400, {"error": {"code": "VALIDATION_ERROR"}})
                order = {"id": "ord/7", "number": 42, "status": "CREATED", "paid": False, "note": None}
                return self._json(201, order | {"items": [body]})
            headers = {k.lower(): v for k, v in self.headers.items() if k.lower().startswith("x-")}
            self._json(
                200,
                {
                    "method": self.command,
                    "path": path,
                    "query": {k: v[0] for k, v in parse_qs(query).items()},
                    "headers": headers,
                    "body": json.loads(text) if text else None,
                },
            )

        def _web(self, path: str, text: str) -> None:
            if path == "/login" and self.command == "POST":
                sut.logins += 1
                form = {k: v[0] for k, v in parse_qs(text).items()}
                if form != {"user": "ada", "password": PASSWORD}:
                    return self._html("<p>Wrong password</p>")
                self.send_response(303)
                self.send_header("Set-Cookie", "session=ada; HttpOnly")
                self.send_header("Location", "/shop")
                self.end_headers()
                return None
            if path == "/login":
                return self._html(
                    "<form method=post><label>User <input name=user></label>"
                    "<label>Password <input name=password type=password></label>"
                    "<button>Sign in</button></form>"
                )
            if "session=ada" not in self.headers.get("Cookie", ""):
                return self._html("<h1>Please sign in</h1>")
            self._html(
                "<h1>Welcome ada</h1><a href='/cart'>Cart</a><label>Search <input id=q></label>"
                "<button onclick=\"out.textContent='Found ' + q.value\">Go</button><p id=out></p>"
            )

        def _json(self, status: int, body: Any) -> None:
            self._send(status, "application/json", json.dumps(body))

        def _html(self, body: str) -> None:
            self._send(200, "text/html", body)

        def _send(self, status: int, type: str, body: str) -> None:
            data = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    sut.url = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield sut
    finally:
        server.shutdown()
        server.server_close()
