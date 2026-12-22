"""Fill the empty GitLab project and set it up. It can be repeated: only what is missing is done.

docker compose run --rm api python -m app.scripts.bootstrap_artifacts_repo
"""

from __future__ import annotations

import asyncio
import logging
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

import httpx

from app.config import SettingsError, get_settings
from app.errors import AppError
from app.git_host.base import GitHostError
from app.git_host.gitlab import GitLabHost
from app.git_host.repo import ArtifactsRepo, Identity

TEMPLATE = Path(__file__).parents[2] / "artifacts_template"


async def bootstrap(
    gitlab: GitLabHost, folder: Path, identity: Identity, branch: str, webhook_url: str | None
) -> list[str]:
    """Returns what was done, in words. `folder` is for the local copy."""
    done = []
    repo = ArtifactsRepo(folder, gitlab.remote, identity=identity)
    await repo.prepare()
    try:
        await repo.resolve(branch)
        done.append(f"The branch {branch} already has contents; they were not changed")
    except GitHostError:
        await repo.push_first_commit(TEMPLATE, branch, "Add the Playwright project")
        done.append(f"Pushed the template to {branch}")
    if await gitlab.ensure_settings():
        done.append("Changed the project's merge settings")
    if await gitlab.ensure_protected(branch):
        done.append(f"Protected {branch}: it changes only through merge requests")
    if webhook_url:
        created = await gitlab.ensure_webhook(webhook_url)
        done.append(f"{'Created' if created else 'Checked'} the webhook to {webhook_url}")
    else:
        done.append("No webhook, because GITLAB_WEBHOOK_URL is not set")
    await _check(gitlab, repo, folder, branch)
    done.append("Checked that pushing a branch and opening a merge request work")
    return done


async def _check(gitlab: GitLabHost, repo: ArtifactsRepo, folder: Path, target: str) -> None:
    branch = f"cam-fullstack-testing/check-{uuid4().hex[:8]}"
    async with repo.worktree(folder.with_name(f"check-{uuid4().hex[:8]}"), target, branch) as worktree:
        (worktree.path / "CHECK.md").write_text("Only a check. It can be deleted.\n")
        await worktree.commit("Check the setup")
        await worktree.push()
    try:
        text = "Created by the setup script, and closed again."
        mr = await gitlab.open_mr(branch, target, "Check the setup", text, [])
        await gitlab.close(mr.iid)
    finally:
        await gitlab.delete_branch(branch)


async def main() -> None:
    settings = get_settings()
    async with httpx.AsyncClient(timeout=30, verify=settings.gitlab_verify()) as http:
        gitlab = settings.gitlab(http)
        if gitlab is None:
            raise SettingsError("GITLAB_URL, GITLAB_PROJECT and GITLAB_TOKEN are missing")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            done = await bootstrap(
                gitlab,
                Path(folder) / "repo",
                Identity(settings.git_bot_name, settings.git_bot_email),
                settings.gitlab_default_branch,
                settings.gitlab_webhook_url,
            )
    print("\n".join(f"- {line}" for line in done))


if __name__ == "__main__":
    logging.basicConfig(level=logging.ERROR)
    try:
        asyncio.run(main())
    except (AppError, SettingsError) as exc:
        sys.exit(f"Failed: {exc}")
