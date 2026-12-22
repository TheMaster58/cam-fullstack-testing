"""What people decide in the app. Agents are not needed: `Studio.review` pushes for them."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from app import orchestrator
from app.git_host.base import GitHostError, MRState
from app.models import Role
from tests.conftest import AddUser
from tests.generate.conftest import Studio
from tests.setup.conftest import CLIENT_SECRET

PLAN = "products/orders/a.md"


@pytest.fixture
async def step(studio: Studio) -> Any:
    await studio.begin(True, True)
    return await studio.review()


@pytest.fixture
async def rita(user: AddUser) -> httpx.AsyncClient:
    return await user(Role.qa, login="rita")


async def call(client: httpx.AsyncClient, step: Any, action: str = "", **body: Any) -> httpx.Response:
    url = f"/api/steps/{step.id}"
    return await (client.post(f"{url}/{action}", json=body) if action else client.get(url))


def code(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


async def view(client: httpx.AsyncClient, step: Any) -> Any:
    response = await call(client, step)
    assert response.status_code == 200, response.text
    return response.json()


async def test_what_a_reviewer_sees(studio: Studio, step: Any, user: AddUser) -> None:
    studio.host.add_comment(step.mr_iid, "rolf", "Why?", path=PLAN, line=1)
    seen = await view(await user(Role.viewer), step)
    assert (seen["status"], seen["output_md"], seen["agent_name"]) == ("in_review", "The **plan**", "planner")
    assert seen["mr"]["state"] == "opened" and seen["mr"]["sha"] == step.head_sha
    assert seen["mr"]["problem"] is None and seen["git_problem"] is None
    assert [(d["path"], d["change"]) for d in seen["diff"]] == [(PLAN, "added")]
    [comment] = seen["comments"]
    assert (comment["author"], comment["body"], comment["line"]) == ("rolf", "Why?", 1)
    listed = (await studio.client.get(f"/api/runs/{step.run_id}/steps")).json()
    assert [(s["agent_name"], s["status"]) for s in listed] == [
        ("planner", "in_review"),
        ("writer", "waiting"),
    ]
    assert listed[0]["id"] == str(step.id)


async def test_the_output_can_be_read_without_gitlab(
    studio: Studio, step: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def down(iid: int) -> Any:
        raise GitHostError(502, "gitlab_failed", "GitLab cannot be reached")

    monkeypatch.setattr(studio.host, "get_mr", down)
    seen = await view(studio.client, step)
    assert (seen["output_md"], seen["mr"], seen["git_problem"]) == (
        "The **plan**",
        None,
        "GitLab cannot be reached",
    )


async def test_unknown_step(studio: Studio, step: Any) -> None:
    missing = "00000000-0000-0000-0000-000000000000"
    assert (await studio.client.get(f"/api/steps/{missing}")).status_code == 404
    assert (await studio.client.post(f"/api/steps/{missing}/reject")).status_code == 404


async def test_viewers_only_look(studio: Studio, step: Any, user: AddUser) -> None:
    viewer = await user(Role.viewer)
    bodies: dict[str, dict[str, Any]] = {
        "comment": {"body": "x"},
        "merge": {"head_sha": step.head_sha},
        "request-changes": {"feedback": "x"},
        "edit": {"path": PLAN, "content": "x", "base_sha": step.head_sha},
        "reject": {},
        "rerun": {},
        "rebase": {},
    }
    for action, body in bodies.items():
        assert code(await call(viewer, step, action, **body)) == (403, "forbidden"), action
    assert (await studio.statuses(step.run_id))[1] == ["in_review", "waiting"]


async def test_merge(studio: Studio, step: Any, rita: httpx.AsyncClient) -> None:
    response = await call(rita, step, "merge", head_sha=step.head_sha)
    assert (response.status_code, response.json()["status"]) == (200, "merged"), response.text
    assert await studio.statuses(step.run_id) == ("queued", ["merged", "queued"])
    after = (await studio.steps(step.run_id))[0]
    assert (after.reviewed_by, after.reviewed_via) == ("rita", "app")
    assert PLAN in await studio.content()
    message = await studio.repo.message(after.merge_sha)
    assert "Reviewed-by: rita (via CAM Fullstack Testing)" in message and "step 1/2 planner" in message
    assert code(await call(rita, step, "merge", head_sha=step.head_sha)) == (409, "invalid_state")


async def test_merge_only_what_was_seen(studio: Studio, step: Any) -> None:
    newer = await studio.push({PLAN: "two\n"}, branch=step.branch, start=step.branch)
    response = await call(studio.client, step, "merge", head_sha=step.head_sha)
    assert code(response) == (409, "branch_moved")
    assert response.json()["error"]["message"] == "The merge request changed. Review it again."
    assert (await studio.statuses(step.run_id))[1] == ["in_review", "waiting"]
    assert (await call(studio.client, step, "merge", head_sha=newer)).status_code == 200


async def test_two_people_merge_at_once(studio: Studio, step: Any, rita: httpx.AsyncClient) -> None:
    both = [call(client, step, "merge", head_sha=step.head_sha) for client in (studio.client, rita)]
    assert sorted(r.status_code for r in await asyncio.gather(*both)) == [200, 409]
    assert await studio.statuses(step.run_id) == ("queued", ["merged", "queued"])


@pytest.mark.parametrize("action", ["merge", "reject", "request-changes", "rebase", "edit"])
async def test_already_merged_in_gitlab(studio: Studio, step: Any, action: str) -> None:
    """We had not heard about it. The run goes on, and the person learns why their click did nothing."""
    await studio.host.merge(step.mr_iid, "M", step.head_sha)
    bodies: dict[str, dict[str, Any]] = {
        "merge": {"head_sha": step.head_sha},
        "request-changes": {"feedback": "No!"},
        "edit": {"path": PLAN, "content": "x", "base_sha": step.head_sha},
    }
    response = await call(studio.client, step, action, **bodies.get(action, {}))
    assert code(response) == (409, "already_decided") and "merged" in response.json()["error"]["message"]
    assert await studio.statuses(step.run_id) == ("queued", ["merged", "queued"])
    assert (await studio.steps(step.run_id))[0].reviewed_via == "gitlab"


async def test_reject(studio: Studio, step: Any, rita: httpx.AsyncClient) -> None:
    assert (await call(rita, step, "reject")).json()["status"] == "rejected"
    assert await studio.statuses(step.run_id) == ("rejected", ["rejected", "cancelled"])
    assert (await studio.steps(step.run_id))[0].reviewed_by == "rita"
    assert (await studio.host.get_mr(step.mr_iid)).state == MRState.closed


async def test_comment(studio: Studio, step: Any, rita: httpx.AsyncClient) -> None:
    response = await call(rita, step, "comment", body="Nice\n/merge\n@all look")
    assert response.status_code == 204, response.text
    [posted] = studio.host.entries[step.mr_iid].own_comments
    assert "rita" in posted and "\n/merge" not in posted and "@all" not in posted
    [comment] = (await view(rita, step))["comments"]
    assert (comment["author"], comment["body"]) == ("rita", "Nice\n/merge\n@all look")
    assert code(await call(rita, step, "comment", body=" \n")) == (422, "invalid_request")
    later = (await studio.steps(step.run_id))[1]
    assert code(await call(rita, later, "comment", body="x")) == (409, "no_merge_request")


async def test_request_changes(studio: Studio, step: Any, rita: httpx.AsyncClient) -> None:
    studio.host.add_comment(step.mr_iid, "rolf", "Two words\nplease", path=PLAN, line=3)
    await call(rita, step, "comment", body="And a table")
    body = {"feedback": "Shorter\n/close", "include_mr_comments": True}
    response = await call(rita, step, "request-changes", **body)
    assert (response.status_code, response.json()["status"]) == (200, "queued"), response.text
    assert await studio.statuses(step.run_id) == ("queued", ["queued", "waiting"])
    after = (await studio.steps(step.run_id))[0]
    assert after.attempt == 2 and not after.fresh
    assert after.feedback.startswith("Shorter\n/close")
    assert f"rolf, {PLAN}, line 3" in after.feedback and "please" in after.feedback
    assert "And a table" in after.feedback
    entry = studio.host.entries[step.mr_iid]
    assert entry.mr.draft
    assert "Shorter" in entry.own_comments[-1] and "\n/close" not in entry.own_comments[-1]
    assert "please" not in entry.own_comments[-1]  # it is there already


async def test_request_changes_without_saying_what(studio: Studio, step: Any) -> None:
    for body in ({}, {"feedback": " "}, {"include_mr_comments": True}):
        assert code(await call(studio.client, step, "request-changes", **body)) == (422, "no_feedback"), body
    assert not (await studio.host.get_mr(step.mr_iid)).draft
    studio.host.add_comment(step.mr_iid, "rolf", "Why?")
    response = await call(studio.client, step, "request-changes", include_mr_comments=True)
    assert response.status_code == 200


async def test_a_problem_with_the_comment_changes_nothing(
    studio: Studio, step: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def down(iid: int, body: str) -> None:
        raise GitHostError(502, "gitlab_failed", "GitLab cannot be reached")

    monkeypatch.setattr(studio.host, "comment", down)
    assert code(await call(studio.client, step, "request-changes", feedback="x")) == (502, "gitlab_failed")
    assert (await studio.statuses(step.run_id))[1] == ["in_review", "waiting"]
    assert not (await studio.host.get_mr(step.mr_iid)).draft


async def test_rerun_after_a_failure_keeps_the_feedback(studio: Studio, step: Any) -> None:
    """For example because the sign-in had expired: the agent has never seen the feedback."""
    await call(studio.client, step, "request-changes", feedback="Shorter")
    async with studio.db.begin() as session:
        await orchestrator.step_started(session, step.id)
        await orchestrator.step_failed(session, step.id, "Broken")
    assert (await call(studio.client, step, "rerun")).json()["status"] == "queued"
    after = (await studio.steps(step.run_id))[0]
    assert (after.attempt, after.feedback, after.fresh) == (3, "Shorter", False)


async def test_conflict(studio: Studio, step: Any) -> None:
    await studio.push({PLAN: "other\n"})
    seen = await view(studio.client, step)
    assert seen["mr"]["has_conflicts"] and "conflicts" in seen["mr"]["problem"]
    assert code(await call(studio.client, step, "merge", head_sha=step.head_sha)) == (409, "not_mergeable")
    assert code(await call(studio.client, step, "rebase")) == (409, "not_mergeable")
    response = await call(studio.client, step, "rerun", fresh=True)
    assert response.json()["status"] == "queued"
    after = (await studio.steps(step.run_id))[0]
    assert after.fresh and after.feedback is None


async def test_rebase(studio: Studio, step: Any) -> None:
    await studio.push({"products/orders/b.md": "b\n"})
    assert (await call(studio.client, step, "rebase")).status_code == 200
    sha = (await view(studio.client, step))["mr"]["sha"]
    assert sha != step.head_sha
    assert code(await call(studio.client, step, "merge", head_sha=step.head_sha)) == (409, "branch_moved")
    assert (await call(studio.client, step, "merge", head_sha=sha)).status_code == 200


async def edit(client: httpx.AsyncClient, step: Any, content: str = "new\n", **body: Any) -> httpx.Response:
    return await call(
        client, step, "edit", **({"path": PLAN, "base_sha": step.head_sha} | body), content=content
    )


async def test_edit(studio: Studio, step: Any, rita: httpx.AsyncClient) -> None:
    response = await edit(rita, step, "ünï\r\ntwo\n")
    assert response.status_code == 200, response.text
    sha = response.json()["head_sha"]
    assert sha == (await studio.host.get_mr(step.mr_iid)).sha != step.head_sha
    await studio.repo.fetch()
    assert await studio.repo.read(step.branch, PLAN) == "ünï\r\ntwo\n".encode()
    assert "Co-authored-by: rita <" in await studio.repo.message(step.branch)
    assert "Bot" in await studio.repo.author(step.branch)
    assert (await studio.statuses(step.run_id))[1] == ["in_review", "waiting"]
    new = await edit(rita, step, path="products/orders/features/new.feature", base_sha=sha)
    assert new.status_code == 200


async def test_edit_while_somebody_else_does(studio: Studio, step: Any) -> None:
    await studio.push({PLAN: "two\n"}, branch=step.branch, start=step.branch)
    assert code(await edit(studio.client, step)) == (409, "changed")
    assert await studio.repo.read(step.branch, PLAN) == b"two\n"
    # Another file has not changed since
    other = await edit(studio.client, step, path="products/orders/README.md")
    assert other.status_code == 200, other.text


@pytest.mark.parametrize(
    "path",
    [
        "package.json",
        "products/billing/a.md",
        "products/orders/../billing/a.md",
        "products/orders/../../../../outside.md",
        "/products/orders/a.md",
        "products/orders/",
        "products/orders/a\\..\\..\\..\\b.md",
        "products/orders/.git/config",
        "products/orders/a\0.md",
        "products/orders/C:/x.md",
        "products/orders/runs/2026-01-01_r1_x/run.yaml",
    ],
)
async def test_edit_only_files_of_the_product(studio: Studio, step: Any, path: str) -> None:
    assert code(await edit(studio.client, step, path=path)) == (422, "rules")
    assert (await studio.host.get_mr(step.mr_iid)).sha == step.head_sha


async def test_edit_the_files_of_the_step(studio: Studio, step: Any) -> None:
    folder = (await studio.run(step.run_id)).runs_path
    assert (await edit(studio.client, step, path=f"{folder}/01-planner/plan.md")).status_code == 200
    assert code(await edit(studio.client, step, path=f"{folder}/02-writer/plan.md")) == (422, "rules")


@pytest.mark.parametrize("secret", [CLIENT_SECRET, "gho_of_ada_1", "glpat-0123456789abcdefghij"])
async def test_edit_without_secrets(studio: Studio, step: Any, secret: str) -> None:
    await studio.with_secret()
    response = await edit(studio.client, step, f"It is {secret}\n")
    assert code(response) == (422, "rules") and secret not in response.text
    assert (await studio.host.get_mr(step.mr_iid)).sha == step.head_sha


async def test_edit_nothing(studio: Studio, step: Any) -> None:
    assert code(await edit(studio.client, step, "one\n")) == (422, "no_change")


async def test_edit_only_in_review(studio: Studio, step: Any) -> None:
    await call(studio.client, step, "request-changes", feedback="x")
    assert code(await edit(studio.client, step)) == (409, "invalid_state")
    assert code(await call(studio.client, step, "rebase")) == (409, "invalid_state")
    assert code(await call(studio.client, step, "reject")) == (409, "invalid_state")


async def test_open_reviews(studio: Studio, step: Any, rita: httpx.AsyncClient) -> None:
    """On the dashboard. Those of runs that you have started come first."""
    await studio.another_suite()
    environment = {"environment_id": studio.qa["id"], "instructions": "x"}
    url = f"/api/suites/{studio.suite_row['id']}/generate"
    own = (await rita.post(url, json=environment)).json()["id"]
    await studio.review({"products/orders/b.md": "b\n"}, run_id=own)
    third = {"name": "Third", "pipeline_id": studio.pipeline["id"], "spec": "x"}
    studio.suite_row = await studio.suite(**third)
    await studio.generate()  # nothing to review yet

    async def listed(client: httpx.AsyncClient) -> list[tuple[int, bool, str]]:
        found = (await client.get("/api/dashboard/reviews")).json()
        return [(r["run"]["id"], r["mine"], r["step"]["agent_name"]) for r in found]

    assert await listed(rita) == [(own, True, "planner"), (step.run_id, False, "planner")]
    assert await listed(studio.client) == [(step.run_id, True, "planner"), (own, False, "planner")]


async def test_steps_with_one_merge_request_are_one_review(studio: Studio) -> None:
    await studio.begin(False, True)
    step = await studio.review()
    [found] = (await studio.client.get("/api/dashboard/reviews")).json()
    assert found["step"]["position"] == 2 and found["step"]["mr_iid"] == step.mr_iid


async def test_events_say_which_step_they_belong_to(studio: Studio, step: Any) -> None:
    await call(studio.client, step, "comment", body="Hello")
    await call(studio.client, step, "reject")  # the end of the stream
    text = (await studio.client.get(f"/api/runs/{step.run_id}/events")).text
    events = [json.loads(line[6:]) for line in text.splitlines() if line.startswith('data: {"')]
    assert {e["step_id"] for e in events if e["type"] == "review.comment"} == {str(step.id)}
    assert all(e["created_at"] for e in events)
