"""What only GitLab does: errors, webhooks and the scripts that set it up."""

import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.config import Settings, SettingsError, load_settings
from app.errors import AppError
from app.git_host.base import GitHostError, WebhookEvent
from app.git_host.gitlab import GitLabHost
from app.scripts import local_gitlab
from app.scripts.bootstrap_artifacts_repo import bootstrap
from tests.git_host.conftest import BOT, SECRET, Remote

TOKEN = "glpat-very-secret"
MERGED = {
    "object_kind": "merge_request",
    "project": {"path_with_namespace": "qa/tests"},
    "object_attributes": {"iid": 5, "action": "merge", "state": "merged"},
}


def host(handler: Any = None) -> GitLabHost:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler or (lambda r: httpx.Response(500))))
    return GitLabHost(http, "https://gitlab.test", "qa/tests", TOKEN, webhook_secret=SECRET)


@pytest.mark.parametrize(
    ("answer", "status", "part"),
    [
        (httpx.Response(401, json={"message": "401 Unauthorized"}), 502, "refused our access token"),
        (httpx.Response(403, json={"message": f"403 {TOKEN}"}), 502, "may not do this"),
        (httpx.Response(500, text=f"<html>{TOKEN}"), 502, "did not answer as expected (500)"),
        (httpx.Response(302, headers={"Location": "https://sso.test"}), 502, "as expected (302)"),
        (httpx.Response(200, text="<html>Sign in"), 502, "did not answer as expected"),
        (httpx.ConnectError("no route"), 502, "cannot be reached"),
        (httpx.ReadTimeout("slow"), 502, "cannot be reached"),
    ],
)
async def test_errors_are_explained(answer: Any, status: int, part: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["PRIVATE-TOKEN"] == TOKEN
        if isinstance(answer, Exception):
            raise answer
        return answer  # type: ignore[no-any-return]

    with pytest.raises(GitHostError) as caught:
        await host(handler).get_mr(1)
    assert caught.value.status == status and part in caught.value.message
    assert TOKEN not in caught.value.message and TOKEN not in repr(host())


async def test_gitlab_deletes_the_branch_at_the_same_time() -> None:
    """After a merge it does so in the background, and our own request then fails."""
    asked = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal asked
        asked += 1
        failed = httpx.Response(400, json={"message": "9:reference update failed"})
        return failed if asked < 2 else httpx.Response(404, json={})

    await host(handler).delete_branch("x")
    assert asked == 2


OPEN = {
    "iid": 3,
    "state": "opened",
    "title": "T",
    "web_url": "u",
    "source_branch": "new",
    "target_branch": "main",
    "sha": "a",
    "draft": False,
    "has_conflicts": False,
    "detailed_merge_status": "mergeable",
}


@pytest.mark.parametrize(
    ("approvals", "problem"),
    [
        (httpx.Response(200, json={"approvals_left": 2}), "Waiting for 2 approvals in GitLab"),
        (httpx.Response(200, json={"approvals_left": 1}), "Waiting for 1 approval in GitLab"),
        (httpx.Response(200, json={}), "Approvals are missing in GitLab"),
        (httpx.Response(403), "Approvals are missing in GitLab"),
    ],
)
async def test_approval_rules(approvals: httpx.Response, problem: str) -> None:
    """Only paid versions of GitLab have them, so the local one cannot show this."""
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request.method)
        if request.url.path.endswith("/merge_requests/3/approvals"):
            return approvals
        return httpx.Response(
            200, json=OPEN | {"detailed_merge_status": "not_approved", "commit": {"id": "a"}}
        )

    assert (await host(handler).get_mr(3)).problem == problem
    with pytest.raises(GitHostError, match=problem):
        await host(handler).merge(3, "M", "a")
    assert "PUT" not in sent


async def test_gitlab_does_not_know_a_new_branch_yet() -> None:
    asked = 0
    mr = OPEN

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal asked
        if request.method == "POST":
            asked += 1
            problem = httpx.Response(400, json={"message": {"source_branch": ["does not exist"]}})
            return problem if asked < 3 else httpx.Response(201, json=mr)
        return httpx.Response(200, json=mr | {"commit": {"id": "a"}})

    assert (await host(handler).open_mr("new", "main", "T", "", [])).iid == 3
    assert asked == 3


def headers(**changes: str) -> dict[str, str]:
    return {"X-Gitlab-Token": SECRET, "X-Gitlab-Event": "Merge Request Hook", **changes}


def test_webhooks() -> None:
    gitlab = host()
    body = json.dumps(MERGED).encode()
    assert gitlab.verify_webhook(headers(), body) == WebhookEvent(iid=5, action="merge")
    lower = {k.lower(): v for k, v in headers().items()}
    assert gitlab.verify_webhook(lower, body) == WebhookEvent(iid=5, action="merge")
    push = json.dumps({"object_kind": "push"}).encode()
    assert gitlab.verify_webhook(headers(), push) is None
    other = json.dumps(MERGED | {"project": {"path_with_namespace": "qa/other"}}).encode()
    assert gitlab.verify_webhook(headers(), other) is None


@pytest.mark.parametrize("wrong", ["", "x", SECRET + "x", "ü"])
def test_forged_webhooks(wrong: str) -> None:
    with pytest.raises(AppError) as caught:
        host().verify_webhook({"X-Gitlab-Token": wrong}, json.dumps(MERGED).encode())
    assert caught.value.status == 401
    with pytest.raises(AppError):
        host().verify_webhook({}, json.dumps(MERGED).encode())


def test_webhooks_without_a_secret_or_sense() -> None:
    http = httpx.AsyncClient()
    without = GitLabHost(http, "https://gitlab.test", "qa/tests", TOKEN, webhook_secret=None)
    with pytest.raises(AppError):
        without.verify_webhook({"X-Gitlab-Token": ""}, json.dumps(MERGED).encode())
    for body in (b"", b"[]", b"nope", b'{"object_kind": "merge_request"}'):
        with pytest.raises(AppError) as caught:
            host().verify_webhook(headers(), body)
        assert caught.value.status == 400


def test_settings_are_all_or_nothing(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    assert settings.gitlab_token is None  # the app works without GitLab
    for name in Settings.model_fields:
        value = getattr(settings, name)
        if isinstance(value, str | SecretStr):
            text = value.get_secret_value() if isinstance(value, SecretStr) else value
            monkeypatch.setenv(name.upper(), text)
    monkeypatch.setenv("ADMIN_GITHUB_LOGINS", "ada")
    monkeypatch.setenv("GITLAB_URL", "http://gitlab:8929/")
    with pytest.raises(SettingsError, match="GITLAB_PROJECT, GITLAB_TOKEN"):
        load_settings(None)
    monkeypatch.setenv("GITLAB_PROJECT", "qa/tests")
    monkeypatch.setenv("GITLAB_TOKEN", TOKEN)
    loaded = load_settings(None)
    assert loaded.gitlab_url == "http://gitlab:8929" and TOKEN not in repr(loaded)
    monkeypatch.setenv("GITLAB_WEBHOOK_URL", "http://api:8000/api/webhooks/gitlab")
    with pytest.raises(SettingsError, match="GITLAB_WEBHOOK_SECRET"):
        load_settings(None)


@pytest.mark.gitlab
@pytest.mark.parametrize("remote", ["gitlab"], indirect=True)
async def test_a_real_webhook(remote: Remote) -> None:
    assert isinstance(remote.host, GitLabHost)
    received: list[tuple[dict[str, str], bytes]] = []
    arrived = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            received.append((dict(self.headers), self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(204)
            self.end_headers()
            if b'"action":"close"' in received[-1][1]:
                arrived.set()

        def log_message(self, *args: Any) -> None:
            pass

    server = HTTPServer(("0.0.0.0", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        await remote.host.ensure_webhook(f"http://host.docker.internal:{server.server_port}/hook")
        branch, _ = await remote.push({"a.txt": "1\n"})
        mr = await remote.host.open_mr(branch, remote.target, "A", "", [])
        await remote.host.close(mr.iid)
        assert arrived.wait(30), "GitLab did not call"
    finally:
        server.shutdown()
        server.server_close()
    events = [remote.host.verify_webhook(h, b) for h, b in received]
    assert WebhookEvent(iid=mr.iid, action="close") in events


@pytest.mark.gitlab
async def test_bootstrap_twice(tmp_path: Path, gitlab_admin: local_gitlab.Admin) -> None:
    project = gitlab_admin.create_project(f"test-bootstrap-{secrets.token_hex(4)}")
    async with httpx.AsyncClient(timeout=30) as http:
        gitlab = GitLabHost(http, project.url, project.path, project.token, webhook_secret=SECRET)
        hook = "http://api:8000/api/webhooks/gitlab"
        first = await bootstrap(gitlab, tmp_path / "mirror", BOT, "main", hook)
        assert "pushed the template" in " ".join(first).lower()
        api = httpx.Client(headers={"PRIVATE-TOKEN": project.token})
        commit = api.get(gitlab.api_url + "/repository/commits/main").json()["id"]
        second = await bootstrap(gitlab, tmp_path / "mirror2", BOT, "main", hook)
        assert "pushed the template" not in " ".join(second).lower()
        assert api.get(gitlab.api_url + "/repository/commits/main").json()["id"] == commit
        [found] = api.get(gitlab.api_url + "/hooks").json()
        assert found["url"] == hook and found["merge_requests_events"] and not found["push_events"]
        [rule] = api.get(gitlab.api_url + "/protected_branches").json()
        assert [a["access_level"] for a in rule["push_access_levels"]] == [0]
        assert [a["access_level"] for a in rule["merge_access_levels"]] == [40]
        settings = api.get(gitlab.api_url + "").json()
        assert settings["merge_method"] == "merge" and settings["squash_option"] == "never"
        assert settings["remove_source_branch_after_merge"]
        assert not settings["only_allow_merge_if_all_discussions_are_resolved"]
        assert [b["name"] for b in api.get(gitlab.api_url + "/repository/branches").json()] == [
            "main"
        ]  # the check cleans up
        files = {
            f["path"] for f in api.get(gitlab.api_url + "/repository/tree?recursive=true&per_page=100").json()
        }
        assert {"package-lock.json", "common/api.ts", "products/example/services.json"} <= files
        assert not any("node_modules" in f for f in files)
