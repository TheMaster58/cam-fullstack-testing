"""The app as on a server: only reachable with HTTPS, with a backup that can be restored.

Uses the images that `docker compose build` has made. Its name, ports and volumes are its own.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import ssl
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.fernet import Fernet

from tests.operation.test_restarts import SIGN_IN

pytestmark = pytest.mark.containers
ROOT = Path(__file__).parents[3]
HTTP, HTTPS = 18081, 18443
URL = f"https://localhost:{HTTPS}"
IMAGES = [f"cam-fullstack-testing-{name}" for name in ("api", "worker", "web")]


class Server:
    def __init__(self, folder: Path) -> None:
        settings = {
            "CAM_SECRET_KEY": Fernet.generate_key().decode(),
            "GITHUB_CLIENT_ID": "none",
            "GITHUB_CLIENT_SECRET": "none",
            "GITHUB_OAUTH_CALLBACK_URL": "http://wrong.example",
            "ADMIN_GITHUB_LOGINS": "ada",
        }
        env_file = folder / "server.env"
        env_file.write_text("".join(f"{name}={value}\n" for name, value in settings.items()))
        files = ["docker-compose.yml", "deploy/server.yml", "backend/tests/operation/server.yaml"]
        self.env = os.environ | {
            "COMPOSE_PROJECT_NAME": "cft-server-test",
            "COMPOSE_PATH_SEPARATOR": ":",
            "COMPOSE_FILE": ":".join(files),
            "CFT_TEST_ENV_FILE": env_file.as_posix(),
            "POSTGRES_PASSWORD": secrets.token_hex(16),
            "REDIS_PASSWORD": secrets.token_hex(16),
            "DOMAIN": "localhost",
            "TLS": "tls internal",
            "HTTP_PORT": str(HTTP),
            "HTTPS_PORT": str(HTTPS),
            "IMAGES": "cft-server-test",
            "VERSION": "test",
        }

    def run(self, *command: str, text: str | None = None, fails: bool = False) -> str:
        done = subprocess.run(
            command, cwd=ROOT, env=self.env, input=text, capture_output=True, encoding="utf-8", timeout=200
        )
        assert (done.returncode != 0) == fails, done.stdout[-3000:] + done.stderr[-3000:]
        return done.stdout.strip()

    def compose(self, *args: str, text: str | None = None) -> str:
        return self.run("docker", "compose", *args, text=text)

    def script(self, name: str, *args: str, fails: bool = False) -> str:
        # On Windows, the first "bash" is often that of WSL, which has no Docker
        bash = "C:/Program Files/Git/bin/bash.exe" if sys.platform == "win32" else shutil.which("bash")
        assert bash
        return self.run(bash, f"deploy/{name}.sh", *args, fails=fails)

    def published(self) -> set[tuple[str, int]]:
        rows = [json.loads(line) for line in self.compose("ps", "--format", "json").splitlines()]
        return {
            (r["Service"], p["PublishedPort"]) for r in rows for p in r["Publishers"] if p["PublishedPort"]
        }


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Server]:
    server = Server(tmp_path)
    for image in IMAGES:
        server.run("docker", "tag", image, f"cft-server-test/{image}:test")
    try:
        server.compose("up", "-d", "--wait")
        yield server
    finally:
        server.compose("down", "--volumes", "--timeout", "5")
        server.run("docker", "rmi", *(f"cft-server-test/{image}:test" for image in IMAGES))


def test_a_server(server: Server, tmp_path: Path) -> None:
    assert server.published() == {("https", HTTP), ("https", HTTPS)}
    root = server.compose("exec", "-T", "https", "cat", "/data/caddy/pki/authorities/local/root.crt")
    trust = ssl.create_default_context(cadata=root)
    with httpx.Client(base_url=URL, verify=trust, headers={"Origin": URL}, timeout=30) as client:

        def ok(method: str, path: str, body: Any = None) -> Any:
            response = client.request(method, f"/api{path}", json=body)
            assert response.is_success, response.text
            return response.json() if response.content else None

        assert httpx.get(f"http://localhost:{HTTP}/").headers["Location"] == "https://localhost/"
        page = client.get("/runs")
        assert page.status_code == 200 and "max-age" in page.headers["Strict-Transport-Security"]
        # Only for the workers. Here, it is just another address of the frontend
        assert client.get("/internal/runs/1/services/x/token").text == page.text
        assert ok("GET", "/health")["status"] == "ok"

        login = client.get("/api/auth/login")
        assert "Secure" in login.headers["Set-Cookie"]
        sent = parse_qs(urlsplit(login.headers["Location"]).query)
        assert sent["redirect_uri"] == ["https://localhost/api/auth/callback"]

        sid = server.compose("exec", "-T", "api", "python", "-", text=SIGN_IN)
        client.cookies.set("cft_session", sid.splitlines()[-1])
        ok("PUT", "/secrets/PASSWORD", {"value": "hunter2-hunter2"})
        product = ok("POST", "/products", {"slug": "orders", "name": "Orders"})
        file = Path(server.script("backup", tmp_path.as_posix()))
        assert not list(tmp_path.glob("*.part")) and b"hunter2" not in file.read_bytes()

        ok("DELETE", f"/products/{product['id']}")
        ok("POST", "/products", {"slug": "later", "name": "Later"})
        broken = tmp_path / "broken.dump"
        broken.write_bytes(file.read_bytes()[:5000])
        server.script("restore", broken.as_posix(), fails=True)
        assert [p["slug"] for p in ok("GET", "/products")] == ["later"]  # nothing happened

        server.script("restore", file.as_posix())
        assert [p["slug"] for p in ok("GET", "/products")] == ["orders"]
        assert [s["name"] for s in ok("GET", "/secrets")] == ["PASSWORD"]

    # Git in the workers trusts a company's certificate, if it is given
    server.compose("exec", "-T", "worker-tests", "sh", "-c", "cat > /tmp/ca.pem", text=root)
    for bundle, trusted in (("/tmp/ca.pem", True), ("/etc/ssl/certs/ca-certificates.crt", False)):
        ask = (
            "at=localhost:443:$(getent hosts https | cut -d' ' -f1); "
            f"git -c http.sslCAInfo={bundle} -c http.curloptResolve=$at "
            "ls-remote https://localhost/x.git 2>&1"
        )
        answer = server.compose("exec", "-T", "worker-tests", "sh", "-c", f"{ask} || true")
        assert ("not valid: is this a git repository" in answer) == trusted, answer
        assert ("certificate" in answer) != trusted, answer
