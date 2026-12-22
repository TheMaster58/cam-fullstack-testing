"""Work with git, against a repository in a local folder."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.git_host.base import GitHostError
from app.git_host.repo import ArtifactsRepo, Remote
from tests.git_host.conftest import BOT, fake_remote

ODD = ["with space.txt", "ünï.txt", "-dash.txt", "[glob]*.txt" if sys.platform != "win32" else "[glob].txt"]


@pytest.fixture
async def repo(tmp_path: Path) -> ArtifactsRepo:
    _, repo = await fake_remote(tmp_path)
    first = tmp_path / "first"
    (first / "products/orders").mkdir(parents=True)
    (first / "node_modules/x").mkdir(parents=True)
    (first / "node_modules/x/index.js").write_text("x")
    (first / ".gitignore").write_text("node_modules/\n")
    (first / "README.md").write_bytes(b"hello\r\n")
    for name in ODD:
        (first / "products/orders" / name).write_text(name, "utf-8")
    await repo.push_first_commit(first, "main", "First")
    return repo


async def test_read_any_version(repo: ArtifactsRepo) -> None:
    sha = await repo.resolve("main")
    assert len(sha) == 40 and await repo.resolve(sha) == sha
    assert await repo.tree("main", "") == sorted(
        [".gitignore", "README.md", *(f"products/orders/{n}" for n in ODD)], key=lambda n: n.encode()
    )
    assert len(await repo.tree(sha, "products/orders")) == len(ODD)
    assert await repo.tree(sha, "products/nope") == []
    for name in ODD:
        assert await repo.read(sha, f"products/orders/{name}") == name.encode()
    assert await repo.read("main", "README.md") == b"hello\r\n"  # bytes are left alone


@pytest.mark.parametrize(
    "ref",
    ["nope", "", "--upload-pack=x", "-h", "main..x", "main~1", "a b", "HEAD", "0" * 40, "@{-1}", "a\nb"],
)
async def test_unknown_or_tricky_versions(repo: ArtifactsRepo, ref: str) -> None:
    with pytest.raises(GitHostError) as caught:
        await repo.resolve(ref)
    assert caught.value.status == 422


@pytest.mark.parametrize("path", ["nope.txt", "products", "../x", "/etc/passwd", "", "-x", "a\0b"])
async def test_unknown_or_tricky_paths(repo: ArtifactsRepo, path: str) -> None:
    with pytest.raises(GitHostError) as caught:
        await repo.read("main", path)
    assert caught.value.status == 404


async def test_commit_and_push(repo: ArtifactsRepo, tmp_path: Path) -> None:
    async with repo.worktree(tmp_path / "w", "main", "r1/01-writer") as worktree:
        assert worktree.path == tmp_path / "w"
        assert await worktree.commit("Nothing") is None
        (worktree.path / "new -file.txt").write_text("x")
        (worktree.path / "README.md").unlink()
        os.makedirs(worktree.path / "node_modules")  # linked there for the tests
        (worktree.path / "node_modules/a.js").write_text("a")
        sha = await worktree.commit("Tests\n\nText", {"Triggered-by": "ada\nEvil: yes"})
        assert sha
        await worktree.push()
    assert not (tmp_path / "w").exists()
    await repo.fetch()
    assert await repo.resolve("r1/01-writer") == sha
    names = await repo.tree(sha, "")
    assert "new -file.txt" in names and "README.md" not in names
    assert not any("node_modules" in name for name in names)
    assert await repo.message(sha) == "Tests\n\nText\n\nTriggered-by: ada Evil: yes"
    shown = await repo.author(sha)
    assert shown == "Test Bot <bot@example.test>"


async def test_a_branch_that_moved_is_not_overwritten(repo: ArtifactsRepo, tmp_path: Path) -> None:
    async def change(text: str, start: str, expected: str | None = None) -> str:
        async with repo.worktree(tmp_path / text, start, "step") as worktree:
            (worktree.path / "x.txt").write_text(text)
            sha = await worktree.commit(text)
            assert sha
            await worktree.push(expected=expected)
            return sha

    first = await change("one", "main")
    with pytest.raises(GitHostError) as caught:
        await change("two", "main")
    assert (caught.value.status, caught.value.code) == (409, "branch_moved")
    with pytest.raises(GitHostError):
        await change("three", "main", expected=await repo.resolve("main"))
    fourth = await change("four", "main", expected=first)  # starts over
    await repo.fetch()
    assert await repo.resolve("step") == fourth


async def test_many_at_the_same_time(repo: ArtifactsRepo, tmp_path: Path) -> None:
    async def one(n: int) -> None:
        async with repo.worktree(tmp_path / f"w{n}", "main", f"b{n}") as worktree:
            (worktree.path / f"{n}.txt").write_text(str(n))
            await worktree.commit(str(n))
            await worktree.push()
            await repo.fetch()

    await asyncio.gather(*(one(n) for n in range(6)))
    for n in range(6):
        assert await repo.read(f"b{n}", f"{n}.txt") == str(n).encode()


async def test_worktrees_are_always_removed(repo: ArtifactsRepo, tmp_path: Path) -> None:
    with pytest.raises(ZeroDivisionError):
        async with repo.worktree(tmp_path / "w", "main") as worktree:
            (worktree.path / "x").write_text("x")
            1 / 0  # noqa: B018
    assert not (tmp_path / "w").exists()

    started = asyncio.Event()

    async def work() -> None:
        async with repo.worktree(tmp_path / "w", "main"):
            started.set()
            await asyncio.sleep(60)

    task = asyncio.create_task(work())
    await started.wait()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert not (tmp_path / "w").exists()


async def test_leftovers_of_a_dead_worker(repo: ArtifactsRepo, tmp_path: Path) -> None:
    context = repo.worktree(tmp_path / "w", "main")
    await context.__aenter__()  # and then the worker dies
    again = ArtifactsRepo(tmp_path / "mirror", repo.remote, identity=BOT)
    await again.prepare()
    assert not (tmp_path / "w").exists()
    async with again.worktree(tmp_path / "w", "main") as worktree:
        assert (worktree.path / "README.md").exists()


async def test_agents_cannot_redirect_git(repo: ArtifactsRepo, tmp_path: Path) -> None:
    """Whoever writes to `.git` could otherwise make the worker run their hooks."""
    marker = tmp_path / "ran"
    evil = tmp_path / "evil"
    subprocess.run(["git", "init", "-q", evil], check=True)
    hook = evil / ".git/hooks/pre-commit"
    hook.write_text(f"#!/bin/sh\ntouch '{marker.as_posix()}'\n")
    hook.chmod(0o755)
    async with repo.worktree(tmp_path / "w", "main", "b") as worktree:
        (worktree.path / ".git").unlink()
        (worktree.path / ".git").write_text(f"gitdir: {(evil / '.git').as_posix()}\n")
        (worktree.path / "x.txt").write_text("x")
        sha = await worktree.commit("x")
        assert sha
        await worktree.push()
    await repo.fetch()
    assert await repo.resolve("b") == sha
    assert not marker.exists()


async def test_a_repository_inside_of_the_changes_is_refused(repo: ArtifactsRepo, tmp_path: Path) -> None:
    async with repo.worktree(tmp_path / "w", "main", "b") as worktree:
        subprocess.run(["git", "init", "-q", worktree.path / "products/inner"], check=True)
        with pytest.raises(GitHostError, match="products/inner"):
            await worktree.commit("x")


async def test_the_token_is_never_shown(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    token = "glpat-very-secret"
    remote = Remote("http://127.0.0.1:9/qa/tests.git", token=token)
    repo = ArtifactsRepo(tmp_path / "mirror", remote, identity=BOT)
    with pytest.raises(GitHostError) as caught:
        await repo.prepare()
    assert caught.value.status == 502
    written = caplog.text + str(caught.value) + repr(remote)
    for file in (tmp_path / "mirror").rglob("*"):
        if file.is_file():
            written += file.read_text("latin-1")
    assert token not in written
