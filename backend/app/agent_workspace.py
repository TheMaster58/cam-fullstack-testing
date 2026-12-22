"""Prepares what an agent works with in one step: its folders, the browser session and its tools' settings."""

from __future__ import annotations

import asyncio
from pathlib import Path
from uuid import UUID

from app.environments import resolve_env, resolve_services, secret_values
from app.errors import AppError
from app.models import Environment, Product
from app.node_modules import install
from app.playwright_runner import give_to_test_user, test_user
from app.redact import Redactor
from app.tools import Browser, Kit, RunExtras, prepare_browser


async def prepare(
    kit: Kit,
    *,
    run_id: int,
    step_id: UUID | None,
    product_id: UUID,
    environment_id: UUID,
    workdir: Path,
    private_dir: Path,
    output_dir: Path,
    cancel: asyncio.Event,
) -> RunExtras:
    """Call it before the agent changes anything: the npm packages must be those that people have reviewed.

    `private_dir` must be `workdir`/../private, where the MCP server looks for the browser session.
    """
    assert private_dir == workdir.parent / "private"
    async with kit.db.session() as session:
        product = await session.get_one(Product, product_id)
        environment = await session.get_one(Environment, environment_id)
        if environment.is_production:
            message = f"Agents do not work in {environment.name}, a production environment"
            raise AppError(403, "production", message)
        services = await resolve_services(session, product_id, environment_id)
        env = await resolve_env(session, kit.secrets, product_id, environment_id)
        hidden = await secret_values(session, kit.secrets, product_id, environment_id)
    node_modules = await install(workdir, kit.settings.node_modules_dir, cancel, user=test_user())
    await asyncio.to_thread(_make_folders, workdir, private_dir, output_dir)
    extras = RunExtras(
        kit=kit,
        run_id=run_id,
        step_id=step_id,
        product_id=product_id,
        product_slug=product.slug,
        environment_id=environment_id,
        environment_slug=environment.slug,
        services=services,
        env=env,
        redact=Redactor(hidden),
        node_modules=node_modules,
        private_dir=private_dir,
        output_dir=output_dir,
        browser=Browser(),
        one_at_a_time=asyncio.Lock(),
    )
    await prepare_browser(extras, workdir, cancel)
    return extras


def _make_folders(workdir: Path, private_dir: Path, output_dir: Path) -> None:
    private_dir.mkdir(exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    snapshots = workdir / ".playwright-mcp"  # Playwright MCP writes here, as the test user
    snapshots.mkdir(exist_ok=True)
    give_to_test_user(snapshots)


def briefing(extras: RunExtras) -> str:
    """What an agent must know about the place it works in. Goes in front of its task."""
    product = f"products/{extras['product_slug']}/"
    output = extras["output_dir"].relative_to(extras["private_dir"].parent / "work").as_posix()
    services = [f"- {s.name} ({s.kind}): {s.problem or s.base_url}" for s in extras["services"]]
    lines = [
        "# Your workplace",
        "",
        "The working folder is the test repository. Its README.md explains how tests are written.",
        f"- Change only files in {product}. Changes anywhere else are refused.",
        f"- Put documents about your work, such as plans, into {output}/",
        "",
        f"Services of the product in the environment {extras['environment_slug']}:",
        *services,
    ]
    if note := extras["browser"].note:
        lines += ["", note]
    return "\n".join(lines) + "\n"
