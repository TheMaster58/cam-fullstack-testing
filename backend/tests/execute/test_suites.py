"""Suites, and starting and reading runs. Nothing is executed here."""

from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.models import Role
from app.tags import check_tags
from tests.conftest import AddUser
from tests.execute.conftest import World


@pytest.mark.parametrize(
    "text", ["", "@a", "not @a", "(@a or @b-1.x) and not (@c and @d)", "@a and not not @b"]
)
def test_tag_expressions(text: str) -> None:
    check_tags(text)


@pytest.mark.parametrize(
    "text", ["a", "@a @b", "@a and", "(@a", "@a)", "or @a", "()", "--config=x", "@a\n@b"]
)
def test_wrong_tag_expressions(text: str) -> None:
    with pytest.raises(ValueError, match="tag"):
        check_tags(text)


async def test_suites(world: World) -> None:
    suite = await world.suite(tag_expression="@smoke", default_environment_id=world.qa["id"])
    assert "already exists" in await world.refused(
        "POST", "/suites", {"product_id": suite["product_id"], "name": "All", "kind": "ui"}, 409
    )
    bad = {"product_id": suite["product_id"], "name": "Bad", "kind": "api", "tag_expression": "smoke"}
    assert "@" in await world.refused("POST", "/suites", bad, 422)
    changed = await world.ok("PUT", f"/suites/{suite['id']}", {"name": "Smoke", "kind": "mixed"})
    assert (changed["name"], changed["kind"], changed["tag_expression"]) == ("Smoke", "mixed", "")
    listed = await world.ok("GET", f"/suites?product_id={suite['product_id']}")
    assert [s["name"] for s in listed] == ["Smoke"]
    assert await world.ok("GET", f"/suites?product_id={uuid4()}") == []
    assert "Smoke" in await world.refused("DELETE", f"/products/{suite['product_id']}", None, 409)
    await world.ok("DELETE", f"/suites/{suite['id']}")
    await world.refused("GET", f"/suites/{suite['id']}", None, 404)


async def test_start_a_run(world: World) -> None:
    suite = await world.suite(default_environment_id=world.qa["id"])
    run = await world.ok("POST", f"/suites/{suite['id']}/runs", {})
    newest = await world.repo.resolve("main")
    assert (run["status"], run["ref"], run["commit_sha"]) == ("queued", "main", newest)
    assert (run["suite"]["name"], run["product"]["slug"], run["environment"]["slug"]) == (
        "All",
        "orders",
        "qa",
    )
    assert run["triggered_by"] == "admin-user"

    other = await world.push({"products/orders/x.md": "x"}, branch="draft/ada")
    assert (await world.start(suite, ref="draft/ada"))["commit_sha"] == other
    assert (await world.start(suite, ref=other[:10]))["commit_sha"] == other
    body = {"environment_id": world.qa["id"], "ref": "nope"}
    assert "nope" in await world.refused("POST", f"/suites/{suite['id']}/runs", body, 422)

    runs = await world.ok("GET", "/runs?limit=2")
    assert [r["commit_sha"] for r in runs] == [other, other]
    older = await world.ok("GET", f"/runs?before={runs[-1]['id']}&suite_id={suite['id']}")
    assert [r["id"] for r in older] == [run["id"]]
    assert await world.ok("GET", f"/runs?product_id={uuid4()}") == []


async def test_what_has_runs_cannot_be_deleted(world: World) -> None:
    suite = await world.suite()
    await world.start(suite)
    await world.ok("DELETE", world.cell(world.api, world.qa))
    assert "run" in await world.refused("DELETE", f"/environments/{world.qa['id']}", None, 409)
    assert "run" in await world.refused("DELETE", f"/suites/{suite['id']}", None, 409)


async def test_a_run_needs_an_environment_with_services(world: World) -> None:
    suite = await world.suite()
    assert "environment" in await world.refused("POST", f"/suites/{suite['id']}/runs", {}, 422)
    empty = await world.environment("uat")
    body = {"environment_id": empty["id"]}
    assert "not set up" in await world.refused("POST", f"/suites/{suite['id']}/runs", body, 422)


async def test_destructive_suites_stay_away_from_production(world: World) -> None:
    production = await world.environment("prod", is_production=True)
    await world.settings({"base_url": "http://localhost:9"}, environment=production)
    suite = await world.suite(destructive=True)
    body = {"environment_id": production["id"]}
    assert "production" in await world.refused("POST", f"/suites/{suite['id']}/runs", body, 403)
    await world.start(suite)
    harmless = await world.suite(name="Read only")
    await world.start(harmless, environment_id=production["id"])


async def test_who_may_do_what(world: World, user: AddUser) -> None:
    suite = await world.suite(default_environment_id=world.qa["id"])
    run = await world.ok("POST", f"/suites/{suite['id']}/runs", {})
    viewer, qa = await user(Role.viewer), await user(Role.qa)
    for path in (f"/suites/{suite['id']}", "/runs", f"/runs/{run['id']}", f"/runs/{run['id']}/results"):
        assert (await viewer.get(f"/api{path}")).status_code == 200
    assert (await viewer.post(f"/api/suites/{suite['id']}/runs", json={})).status_code == 403
    assert (await qa.post(f"/api/suites/{suite['id']}/runs", json={})).status_code == 201
    assert (await viewer.delete(f"/api/suites/{suite['id']}")).status_code == 403


async def test_without_gitlab(world: World) -> None:
    from app.git_host.source import RepoSource

    world.app.state.repo = RepoSource(world.folder / "none", None, None)
    suite = await world.suite()
    body = {"environment_id": world.qa["id"]}
    assert "GitLab" in await world.refused("POST", f"/suites/{suite['id']}/runs", body, 503)


# Files of a run


@pytest.fixture
async def files(world: World) -> tuple[Any, Path]:
    run = await world.start(await world.suite())
    folder = world.app.state.settings.artifacts_dir / str(run["id"])
    (folder / "html/data").mkdir(parents=True)
    (folder / "html/index.html").write_text("<!DOCTYPE html><html><head><title>r</title></head></html>")
    (folder / "html/data/a.png").write_bytes(b"png")
    (folder / "attachments/a b").mkdir(parents=True)
    (folder / "attachments/a b/page.html").write_text("<script>steal()</script>")
    (folder.parent / "outside.txt").write_text("private")
    return run, folder


async def test_files_are_downloads(world: World, files: tuple[Any, Path]) -> None:
    run, _ = files
    answer = await world.client.get(f"/api/runs/{run['id']}/artifacts/attachments/a%20b/page.html")
    assert answer.text == "<script>steal()</script>"
    assert answer.headers["content-disposition"].startswith("attachment")
    assert answer.headers["x-content-type-options"] == "nosniff"
    assert "access-control-allow-origin" not in answer.headers  # only with the key of a report
    assert "sandbox" in answer.headers["content-security-policy"]


@pytest.mark.parametrize(
    "path",
    [
        "..%2Foutside.txt",
        "%2E%2E/outside.txt",
        "html/..%2F..%2Foutside.txt",
        "..%5Coutside.txt",
        "%2Fetc%2Fpasswd",
        "C:%5CWindows%5Cwin.ini",
        "html",
        "nope",
        "a%00b",
        "",
    ],
)
async def test_only_files_of_this_run(world: World, files: tuple[Any, Path], path: str) -> None:
    run, _ = files
    answer = await world.client.get(httpx.URL(f"http://localhost:8000/api/runs/{run['id']}/artifacts/{path}"))
    assert answer.status_code == 404
    assert "private" not in answer.text


async def test_links_are_not_followed(world: World, files: tuple[Any, Path]) -> None:
    run, folder = files
    try:
        (folder / "link").symlink_to(folder.parent / "outside.txt")
    except OSError:
        pytest.skip("Windows needs extra rights for links")
    assert (await world.client.get(f"/api/runs/{run['id']}/artifacts/link")).status_code == 404


async def test_the_report_opens_with_its_own_key(
    world: World, files: tuple[Any, Path], client: httpx.AsyncClient
) -> None:
    """The sandboxed report cannot send our cookies, so its address contains a key."""
    run, _ = files
    assert (await client.get(f"/api/runs/{run['id']}/report")).status_code == 401
    answer = await world.client.get(f"/api/runs/{run['id']}/report")
    assert answer.status_code == 303
    address = answer.headers["location"]
    page = await client.get(address)  # without a login
    assert page.status_code == 200
    assert "allow-scripts" in page.headers["content-security-policy"]
    assert "allow-same-origin" not in page.headers["content-security-policy"]
    assert page.headers["referrer-policy"] == "no-referrer"
    assert page.text.index("localStorage") < page.text.index("<title>")
    assert (await client.get(address.replace("index.html", "data/a.png"))).content == b"png"
    for wrong in (
        address.replace("index.html", "..%2Fattachments/a%20b/page.html"),
        address.replace(f"/runs/{run['id']}/", f"/runs/{run['id'] + 1}/"),
    ):
        assert (await client.get(wrong)).status_code in (401, 404)
    without = await world.start(await world.suite(name="Other"))
    assert (await world.client.get(f"/api/runs/{without['id']}/report")).status_code == 404
