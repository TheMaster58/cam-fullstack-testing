"""Whole generate runs: only Copilot and GitLab are fake."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import cam
import pytest
from cam.testing import FakeRun
from sqlalchemy import update

from app.models import Job, JobStatus, User
from tests.generate.conftest import Studio
from tests.setup.conftest import CLIENT_SECRET

FEATURE = """@api
Feature: {name}
  Scenario: one
    When I send a GET request to "/x"
    Then the response status should be 200
"""


def writes(files: dict[str, str], answer: str = "Done") -> Any:
    async def agent(run: FakeRun) -> str:
        for path, text in files.items():
            run.write_file(path, text)
        return answer

    return agent


def feature(name: str) -> dict[str, str]:
    return {f"products/orders/features/api/{name}.feature": FEATURE.format(name=name)}


async def test_three_steps(studio: Studio) -> None:
    await studio.begin(True, True, True)
    plan: dict[str, str] = {}

    async def planner(run: FakeRun) -> str:
        folder = run.prompt.split("such as plans, into ")[1].splitlines()[0]
        run.write_file(f"{folder}test-plan.md", "One scenario")
        run.emit("message.delta", {"text": "The"})
        run.emit("message", {"text": "The plan"})
        assert run.token_provider
        plan["token"] = await run.token_provider("initial")
        return "The plan is ready.\n/merge\nThanks @ada, see `@smoke`"

    studio.sdk.script(planner, writes(feature("a"), "Wrote a feature"), "Looks good")
    async with studio.worker():
        run_id = await studio.generate()
        run = await studio.settled(run_id)
        assert (run.status, run.error) == ("awaiting_review", None)
        assert plan["token"] == "gho_of_ada_1"
        step = (await studio.steps(run_id))[0]
        entry = studio.host.entries[step.mr_iid]
        name = f"[CAM Fullstack Testing] Orders: Smoke! · step 1/3 planner · run #{run_id}"
        assert (entry.mr.title, entry.mr.draft, entry.mr.sha) == (name, False, step.head_sha)
        assert entry.labels == ["cam-fullstack-testing", "product::orders", "step::planner"]
        # GitLab would carry out a line that starts with "/merge", as the app
        assert "The plan is ready." in entry.description and "\n/merge" not in entry.description
        assert "@ada" not in entry.description
        assert f"/runs/{run_id}" in entry.description and "test-plan.md" in entry.description
        files = await studio.content(step.branch)
        folder = f"{run.runs_path}/01-planner"
        assert files[f"{folder}/test-plan.md"] == "One scenario"
        assert "/merge" in files[f"{folder}/output.md"]
        assert f"run: {run_id}" in files[f"{run.runs_path}/run.yaml"]
        assert "attempt: 1" in files[f"{folder}/step.yaml"]
        assert "Triggered-by: ada" in await studio.repo.message(step.branch)
        assert "Bot" in await studio.repo.author(step.branch)

        await studio.merge(step)
        await studio.settled(run_id)
        assert "The plan is ready." in studio.sdk.runs[1].prompt
        assert "Test the orders.\n\nOnly GET." in studio.sdk.runs[1].prompt
        assert "https" in studio.sdk.runs[1].prompt or "http://localhost:9/api" in studio.sdk.runs[1].prompt
        await studio.merge((await studio.steps(run_id))[1])
        await studio.settled(run_id)
        await studio.merge((await studio.steps(run_id))[2], via="app", reviewer="rita")
    assert await studio.statuses(run_id) == ("completed", ["merged"] * 3)
    files = await studio.content()
    assert files.keys() >= {*feature("a"), f"{run.runs_path}/03-reviewer/output.md"}
    stored = await studio.stored(run_id)
    assert {"step.start", "message", "step.end"} <= {e.type for e in stored}
    assert "message.delta" not in {e.type for e in stored}  # only live
    assert all(e.step_id for e in stored)


@pytest.mark.parametrize(("name", "asked"), [("ada.l", ["ada.l"]), ("left-the-company", [])])
async def test_whoever_started_the_run_is_asked_to_review(
    studio: Studio, name: str, asked: list[str]
) -> None:
    await studio.begin(True)
    studio.host.people.add("ada.l")
    async with studio.db.begin() as session:
        await session.execute(update(User).where(User.login == "ada").values(gitlab_username=name))
    studio.sdk.script(writes(feature("a"), "Done"))
    async with studio.worker():
        run = await studio.settled(await studio.generate())
    assert (run.status, run.error) == ("awaiting_review", None)
    assert studio.host.entries[1].reviewers == asked


async def test_steps_without_approval_share_a_merge_request(studio: Studio) -> None:
    await studio.begin(False, True)
    studio.sdk.script(writes(feature("a"), "First"), writes(feature("b"), "Second"))
    async with studio.worker():
        run_id = await studio.generate()
        run = await studio.settled(run_id)
    assert (run.status, run.error) == ("awaiting_review", None)
    assert len(studio.host.entries) == 1 and "First" in studio.sdk.runs[1].prompt
    files = await studio.content((await studio.steps(run_id))[1].branch)
    assert files.keys() >= {*feature("a"), *feature("b")}
    assert files[f"{run.runs_path}/01-planner/output.md"].strip() == "First"
    assert files[f"{run.runs_path}/02-writer/output.md"].strip() == "Second"


NO_CODE = "Feature: a\n  Scenario: b\n    Given nobody wrote this step\n"
BAD: dict[str, tuple[dict[str, str], str]] = {
    "other product": ({"products/billing/a.feature": "x"}, "products/billing/a.feature"),
    "common": ({"common/login.ts": "x"}, "common/login.ts"),
    "package.json": ({"package.json": "{}"}, "package.json"),
    "secret": ({"products/orders/a.md": f"It is {CLIENT_SECRET}"}, "products/orders/a.md"),
    "user's token": ({"products/orders/a.md": "It is gho_of_ada_1"}, "products/orders/a.md"),
    "gherkin": ({"products/orders/features/a.feature": NO_CODE}, "a.feature"),
}


@pytest.mark.parametrize("case", BAD)
async def test_a_broken_rule_is_fixed_by_the_agent(studio: Studio, case: str) -> None:
    await secured(studio)
    files, named = BAD[case]
    fixed = {
        path: "Nothing" for path in files if path.startswith("products/orders/") and "feature" not in path
    }
    fixed |= {path: FEATURE.format(name="a") for path in files if path.startswith("products/orders/features")}
    studio.sdk.script(writes(files, "First answer"), writes(fixed | feature("ok"), "Repaired"))
    async with studio.worker():
        run_id = await studio.generate()
        run = await studio.settled(run_id)
    assert (run.status, run.error) == ("awaiting_review", None)
    assert named in studio.sdk.runs[1].prompt and CLIENT_SECRET not in studio.sdk.runs[1].prompt
    [step] = await studio.steps(run_id)
    assert "First answer" in step.output_md and "Repaired" in step.output_md
    assert {*feature("ok")} <= (await studio.content(step.branch)).keys()
    assert await studio.repo.read(step.branch, "package.json") == await studio.repo.read(
        "main", "package.json"
    )
    assert await studio.repo.read(step.branch, "common/login.ts") != b"x"


@pytest.mark.parametrize("case", ["common", "secret"])
async def test_a_rule_broken_twice_fails(studio: Studio, case: str) -> None:
    await secured(studio)
    files, named = BAD[case]
    studio.sdk.script(writes(files), writes(files))
    async with studio.worker():
        run_id = await studio.generate()
        run = await studio.settled(run_id)
    assert run.status == "error" and named in run.error and CLIENT_SECRET not in run.error
    assert studio.host.entries == {}
    await studio.repo.fetch()
    with pytest.raises(Exception, match="no branch"):
        await studio.repo.resolve((await studio.steps(run_id))[0].branch)


async def secured(studio: Studio) -> None:
    await studio.secret()
    await studio.settings(
        {"base_url": "http://localhost:9/api", "auth_type": "static_bearer"}
        | {"auth_secret": "ORDERS_SECRET"}
    )
    await studio.begin(True)


async def test_what_agents_say_is_redacted(studio: Studio) -> None:
    await secured(studio)

    async def leaks(run: FakeRun) -> str:
        run.emit("tool.end", {"result": {"text": [f"{CLIENT_SECRET}\0"]}})
        return f"I found {CLIENT_SECRET}"

    studio.sdk.script(leaks)
    async with studio.worker():
        run_id = await studio.generate()
        assert (await studio.settled(run_id)).status == "awaiting_review"
    [step] = await studio.steps(run_id)
    assert step.output_md == "I found ***"
    assert CLIENT_SECRET not in json.dumps([e.payload for e in await studio.stored(run_id)])
    assert CLIENT_SECRET not in studio.host.entries[1].description


async def test_changes_requested(studio: Studio) -> None:
    await studio.begin(True)
    seen: dict[str, Any] = {}

    async def improves(run: FakeRun) -> str:
        seen["edit"] = (run.workdir / "products/orders/note.md").read_text()
        seen["draft"] = studio.host.entries[1].mr.draft
        run.write_file("products/orders/features/api/a.feature", FEATURE.format(name="better"))
        return "Better"

    studio.sdk.script(writes(feature("a")), improves)
    async with studio.worker():
        run_id = await studio.generate()
        await studio.settled(run_id)
        [step] = await studio.steps(run_id)
        await studio.repo.fetch()
        await studio.push({"products/orders/note.md": "Edited"}, branch=step.branch, start=step.branch)
        await studio.rerun(step, "Make it better")
        await studio.settled(run_id)
        [again] = await studio.steps(run_id)
    assert seen == {"edit": "Edited", "draft": True}
    assert "Make it better" in studio.sdk.runs[1].prompt
    assert (again.status, again.attempt, again.mr_iid) == ("in_review", 2, step.mr_iid)
    entry = studio.host.entries[1]
    assert not entry.mr.draft and "Better" in entry.own_comments[-1]
    files = await studio.content(step.branch)
    assert "better" in files["products/orders/features/api/a.feature"]
    assert files["products/orders/note.md"] == "Edited"


async def test_fresh_starts_from_main(studio: Studio) -> None:
    await studio.begin(True)
    studio.sdk.script(writes(feature("a")), writes(feature("b")))
    async with studio.worker():
        run_id = await studio.generate()
        await studio.settled(run_id)
        [step] = await studio.steps(run_id)
        await studio.push({"products/orders/new.md": "On main"})
        await studio.rerun(step, fresh=True)
        assert (await studio.settled(run_id)).error is None
    files = await studio.content(step.branch)
    assert "products/orders/new.md" in files and not feature("a").keys() & files.keys()
    assert feature("b").keys() <= files.keys() and len(studio.host.entries) == 1


async def test_no_rerun_after_the_merge_request_was_merged(studio: Studio) -> None:
    await studio.begin(True)
    studio.sdk.script("Done")
    async with studio.worker():
        run_id = await studio.generate()
        await studio.settled(run_id)
        [step] = await studio.steps(run_id)
        await studio.host.merge(step.mr_iid, "M", step.head_sha)
        with pytest.raises(Exception, match="merged"):
            await studio.rerun(step, "More")
    assert await studio.statuses(run_id) == ("completed", ["merged"])


async def test_a_revoked_token(studio: Studio) -> None:
    await studio.begin(True)

    async def refused(run: FakeRun) -> str:
        raise cam.AuthError("GitHub Copilot rejected the user's token: 401")

    async def asks(run: FakeRun) -> str:
        assert run.token_provider
        try:
            return await run.token_provider("initial")
        except Exception as exc:
            raise cam.AuthError(f"Could not get a GitHub token: {exc}") from exc

    studio.sdk.script(refused, asks, "Done")
    async with studio.worker():
        run_id = await studio.generate()
        first = await studio.settled(run_id)
        message = "GitHub no longer accepts your sign-in. Sign in again and press Re-run."
        assert (first.status, first.error) == ("error", message)
        await studio.forget_token()
        await studio.rerun((await studio.steps(run_id))[0])
        assert (await studio.settled(run_id)).error == message
        await studio.rerun((await studio.steps(run_id))[0])
        assert (await studio.settled(run_id)).status == "awaiting_review"


async def test_cancel_while_the_agent_works(studio: Studio) -> None:
    await studio.begin(True)
    started = asyncio.Event()

    async def slow(run: FakeRun) -> str:
        started.set()
        await asyncio.sleep(60)
        return "Never"

    studio.sdk.script(slow)
    async with studio.worker():
        run_id = await studio.generate()
        await asyncio.wait_for(started.wait(), 30)
        await studio.ok("POST", f"/runs/{run_id}/cancel")
        assert (await studio.settled(run_id)).status == "cancelled"
    assert studio.host.entries == {}


async def test_cancel_in_review_closes_the_merge_request(studio: Studio) -> None:
    await studio.begin(True)
    studio.sdk.script("Done")
    async with studio.worker():
        run_id = await studio.generate()
        await studio.settled(run_id)
        answer = await studio.ok("POST", f"/runs/{run_id}/cancel")
    assert answer == {"status": "cancelled", "cancel_requested": False}
    assert studio.host.entries[1].mr.state == "closed"


async def test_a_lost_worker(studio: Studio) -> None:
    """It pushed the branch and opened the merge request, but could not save that."""
    await studio.begin(True)
    studio.sdk.script(writes(feature("a")), "Again")
    async with studio.worker():
        run_id = await studio.generate()
        await studio.settled(run_id)
    [step] = await studio.steps(run_id)
    async with studio.db.begin() as session:
        await session.execute(update(type(step)).values(status="running", mr_iid=None, mr_url=None))
        await session.execute(update(type(await studio.run(run_id))).values(status="running"))
        old = {"status": JobStatus.running, "claimed_by": "dead"}
        await session.execute(update(Job).values(heartbeat_at=None, **old))
        await session.execute(
            update(Job).values(heartbeat_at=Job.created_at - __import__("datetime").timedelta(1))
        )
    async with studio.worker():
        run = await studio.settled(run_id)
        assert run.status == "error" and "unexpectedly" in run.error
        await studio.rerun((await studio.steps(run_id))[0])
        assert (await studio.settled(run_id)).error is None
    assert len(studio.host.entries) == 1
    assert feature("a").keys() <= (await studio.content(step.branch)).keys()


async def test_problems_of_the_configuration_are_shown(studio: Studio) -> None:
    await studio.begin(True)
    agent = await studio.ok("GET", f"/agents/{studio.agents['planner']['id']}")
    body = {k: v for k, v in agent.items() if k not in ("id", "updated_at", "issues")} | {"enabled": False}
    response = await studio.client.put(
        f"/api/agents/{agent['id']}", json=body, headers={"If-Match": agent["updated_at"]}
    )
    assert response.status_code == 200
    async with studio.worker():
        run = await studio.settled(await studio.generate())
    assert run.status == "error" and "planner" in run.error


async def test_no_transaction_stays_open_while_an_agent_works(studio: Studio) -> None:
    await studio.begin(True)
    seen: list[int] = []

    async def looks(run: FakeRun) -> str:
        from sqlalchemy import text

        async with studio.db.session() as session:
            query = "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
            query += "AND state = 'idle in transaction' AND pid <> pg_backend_pid()"
            for _ in range(3):  # others may be about to end theirs
                seen.append((await session.execute(text(query))).scalar_one())
                await asyncio.sleep(0.1)
        return "Done"

    studio.sdk.script(looks)
    async with studio.worker():
        run_id = await studio.generate()
        assert (await studio.settled(run_id)).error is None
    assert min(seen) == 0
