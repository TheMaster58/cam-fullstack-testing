"""Set up the local GitLab for development: a project, a token, and the settings in backend/.env.

docker compose --profile gitlab up -d gitlab       (the first start takes several minutes)
uv run python -m app.scripts.local_gitlab
"""

from __future__ import annotations

import re
import secrets
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from app.config import ENV_FILE

ROOT = Path(__file__).parents[3]
LOCAL_URL = "http://localhost:8929"
GROUP, PROJECT = "qa", "cam-fullstack-testing-artifacts"

# GitLab has no API to create the first token, so this runs inside of it.
_CREATE_TOKEN = """
token = User.find_by_username('root').personal_access_tokens.create!(
  name: 'cam-fullstack-testing setup', scopes: ['api', 'admin_mode'], expires_at: 1.day.from_now)
puts "TOKEN=#{token.token}"
"""


@dataclass(frozen=True)
class Project:
    id: int
    path: str
    token: str = field(repr=False)
    url: str = LOCAL_URL


class Admin:
    def __init__(self, token: str) -> None:
        self._http = httpx.Client(
            base_url=f"{LOCAL_URL}/api/v4", headers={"PRIVATE-TOKEN": token}, timeout=60
        )

    def call(self, method: str, url: str, /, **body: Any) -> Any:
        response = self._http.request(method, url, json=body or None)
        if not response.is_success:
            raise RuntimeError(f"GitLab: {method} {url}: {response.status_code} {response.text[:300]}")
        return response.json() if response.content else None

    def create_project(self, name: str) -> Project:
        """An empty private project and a token for the app. An existing project gets a new token."""
        # Otherwise GitLab refuses to call http://api:8000.
        self.call("PUT", "/application/settings", allow_local_requests_from_web_hooks_and_services=True)
        groups = self.call("GET", f"/groups?search={GROUP}&top_level_only=true")
        group = next((g for g in groups if g["path"] == GROUP), None)
        group = group or self.call("POST", "/groups", name=GROUP, path=GROUP)
        found = self._http.get(f"/projects/{quote(f'{GROUP}/{name}', safe='')}")
        if found.is_success:
            project = found.json()
        else:
            project = self.call(
                "POST", "/projects", name=name, namespace_id=group["id"], visibility="private"
            )
        token = self.call(
            "POST",
            f"/projects/{project['id']}/access_tokens",
            name="cam-fullstack-testing-bot",
            scopes=["api", "write_repository"],
            access_level=40,
            expires_at=str(date.today() + timedelta(days=364)),
        )
        return Project(project["id"], project["path_with_namespace"], token["token"])

    def reviewer_token(self, project: Project) -> str:
        """For tests: a person who may comment."""
        name = "rita.reviewer"
        found = self.call("GET", f"/users?username={name}")
        user = (
            found[0]
            if found
            else self.call(
                "POST",
                "/users",
                username=name,
                name="Rita Reviewer",
                email="rita@example.test",
                password=secrets.token_urlsafe(24),
                skip_confirmation=True,
            )
        )
        member = self._http.post(
            f"/projects/{project.id}/members", json={"user_id": user["id"], "access_level": 30}
        )
        assert member.is_success or member.status_code == 409, member.text
        tomorrow = str(date.today() + timedelta(days=1))
        path = f"/users/{user['id']}/personal_access_tokens"
        token = self.call("POST", path, name="tests", scopes=["api"], expires_at=tomorrow)["token"]
        return str(token)

    def delete_projects(self, prefix: str, older_than: timedelta) -> None:
        """Not the newest ones: they may belong to tests that run at the same time."""
        limit = datetime.now(UTC) - older_than
        for project in self.call("GET", f"/projects?search={prefix}&per_page=100"):
            old = datetime.fromisoformat(project["created_at"]) < limit
            if old and project["path"].startswith(prefix) and not project.get("marked_for_deletion_on"):
                self.call("DELETE", f"/projects/{project['id']}")

    def close(self) -> None:
        self._http.delete("/personal_access_tokens/self")
        self._http.close()


@contextmanager
def admin() -> Iterator[Admin]:
    """Full rights on the local GitLab, until the end of the block."""
    done = subprocess.run(
        ["docker", "compose", "--profile", "gitlab", "exec", "-T", "gitlab", "gitlab-rails", "runner", "-"],
        input=_CREATE_TOKEN,
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=300,
    )
    found = re.search(r"TOKEN=(\S+)", done.stdout)
    if not found:
        raise RuntimeError(f"The local GitLab does not answer. Is it running?\n{done.stderr[-500:]}")
    admin = Admin(found[1])
    try:
        yield admin
    finally:
        admin.close()


def wait_until_ready(timeout_s: float = 900) -> None:
    until = time.monotonic() + timeout_s
    while True:
        try:
            if httpx.get(f"{LOCAL_URL}/users/sign_in", timeout=10).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        if time.monotonic() > until:
            raise RuntimeError(f"{LOCAL_URL} does not answer")
        print("Waiting for GitLab ...", flush=True)
        time.sleep(10)


def main() -> None:
    text = ENV_FILE.read_text("utf-8")
    if re.search(r"^GITLAB_TOKEN=\S", text, re.MULTILINE):
        sys.exit(f"{ENV_FILE} already has a GITLAB_TOKEN. Remove the GITLAB_ lines to start again.")
    wait_until_ready()
    with admin() as gitlab:
        project = gitlab.create_project(PROJECT)
    settings = {
        "GITLAB_URL": "http://gitlab:8929",
        "GITLAB_PROJECT": project.path,
        "GITLAB_TOKEN": project.token,
        "GITLAB_WEBHOOK_SECRET": secrets.token_urlsafe(32),
        "GITLAB_WEBHOOK_URL": "http://api:8000/api/webhooks/gitlab",
    }
    kept = [line for line in text.splitlines() if line.split("=")[0] not in settings]
    added = ["", "# Local GitLab", *(f"{name}={value}" for name, value in settings.items())]
    ENV_FILE.write_text("\n".join(kept + added) + "\n", "utf-8", newline="\n")
    print(f"Created the project {project.path} and added {', '.join(settings)} to {ENV_FILE}")
    try:
        socket.getaddrinfo("gitlab", 8929)
    except OSError:
        print('This computer does not know the name "gitlab" yet. Add this line to the hosts file:')
        print("127.0.0.1 gitlab")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        sys.exit(f"Failed: {exc}")
