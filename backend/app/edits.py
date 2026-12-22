"""Small corrections by reviewers, as commits on the branch of a merge request."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterable
from pathlib import Path
from uuid import uuid4

from app.errors import AppError
from app.git_host.base import GitHostError
from app.git_host.repo import ArtifactsRepo
from app.models import User
from app.rules import allowed, check_changes, check_links, find_secrets


def check_path(path: str, product: str, *step_dirs: str) -> None:
    """Before anything is written: the path comes from a browser."""
    parts = path.split("/")
    strange = re.search(r"[\\:\x00-\x1f\x7f]", path) or any(
        part in ("", ".", "..") or part.lower() == ".git" for part in parts
    )
    if strange or not allowed(path, product, *step_dirs):
        message = f"Only files of the product {product} and of this step can be edited"
        raise AppError(422, "rules", message)


async def commit_edit(
    repo: ArtifactsRepo,
    folder: Path,
    branch: str,
    *,
    path: str,
    content: str,
    base_sha: str,
    product: str,
    step_dirs: Iterable[str],
    known_secrets: Iterable[str],
    user: User,
) -> str:
    """The new commit. `base_sha` is the version that the reviewer has started from."""
    own = tuple(step_dirs)
    check_path(path, product, *own)
    head = await repo.resolve(branch)
    if await _read(repo, base_sha, path) != await _read(repo, head, path):
        raise AppError(409, "changed", f"{path} was changed in the meantime. Reload it and try again.")
    async with repo.worktree(folder / uuid4().hex, head, branch) as tree:
        await asyncio.to_thread(_write, tree.path, path, content)
        changes = await tree.changes()
        problems = check_changes({change.path: change.kind for change in changes}, product, *own)
        problems += check_links(changes, product, *own)
        problems += find_secrets(await tree.diff(), known_secrets)
        if problems:
            raise AppError(422, "rules", "\n".join(problems))
        # The address that GitHub gives everybody. It connects the commit with the person.
        author = f"{user.login} <{user.github_id}+{user.login}@users.noreply.github.com>"
        sha = await tree.commit(f"Edit {path}", {"Co-authored-by": author})
        if sha is None:
            raise AppError(422, "no_change", "The file already has this content")
        await tree.push()  # refused if the branch has moved
        return sha


async def _read(repo: ArtifactsRepo, ref: str, path: str) -> bytes | None:
    sha = await repo.resolve(ref)
    try:
        return await repo.read(sha, path)
    except GitHostError as exc:
        if exc.status != 404:
            raise
        return None


def _write(root: Path, path: str, content: str) -> None:
    root = root.resolve()
    file = root / path
    refused = AppError(422, "rules", f"{path} is not a normal file")
    try:
        if file.resolve() != file or file.is_dir():  # through a link, it could be anywhere
            raise refused
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content.encode())
    except (OSError, UnicodeEncodeError):
        raise refused from None
