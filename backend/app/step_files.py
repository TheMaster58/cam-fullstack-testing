"""The texts that a step leaves behind: its files in the test repository and its merge request."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.credentials import TOKEN
from app.models import RunStep

_MAX_SHOWN_FILES = 100
_MAX_OUTPUT = 50_000  # GitLab allows a million characters


@dataclass(frozen=True)
class StepText:
    """What the texts are about. For steps that share a merge request, the last of them."""

    run_id: int
    position: int
    count: int
    agent: str
    attempt: int
    suite: str
    product: str
    environment: str
    pipeline: str
    triggered_by: str
    link: str

    @property
    def name(self) -> str:
        return f"step {self.position}/{self.count} {self.agent}"

    @property
    def title(self) -> str:
        return f"[CAM Fullstack Testing] {self.suite} · {self.name} · run #{self.run_id}"

    @property
    def labels(self) -> list[str]:
        return ["cam-fullstack-testing", f"product::{self.product}", f"step::{self.agent}"]


def step_folder(runs_path: str, step: RunStep) -> str:
    """Where a step may write besides the product's tests."""
    return f"{runs_path}/{step.position:02}-{step.agent_name}"


def to_yaml(values: Mapping[str, Any]) -> str:
    """JSON values are valid YAML."""
    return "".join(f"{key}: {json.dumps(value, ensure_ascii=False)}\n" for key, value in values.items())


def hide_tokens(text: str) -> str:
    """What looks like a token would keep the step from being pushed."""
    return TOKEN.sub("***", text)


def harmless(text: str) -> str:
    """For GitLab, which carries out lines like "/merge" as the author of a text: us.

    It would also notify the people and groups whose names follow an "@", as in the tag @smoke.
    """
    text = re.sub(r"(?m)^([\s>*+\-\d.]*)/", r"\1\\/", text)
    return re.sub(r"@(?=\w)", "@\u200b", text)


def describe(
    about: StepText,
    outputs: Sequence[tuple[str, str]],
    changed: Mapping[str, str],
    tests: Mapping[str, Any] | None,
    prompts: Mapping[str, int],
) -> str:
    """The merge request's description. `outputs`: agent and its final message."""
    lines = []
    for agent, output in outputs:
        lines += [f"## {agent}", "", harmless(_cut(output)), ""]
    lines += ["## Changed files", ""]
    lines += [
        f"- `{_one_line(path)}` ({change})" for path, change in list(changed.items())[:_MAX_SHOWN_FILES]
    ]
    if len(changed) > _MAX_SHOWN_FILES:
        lines.append(f"- and {len(changed) - _MAX_SHOWN_FILES} more")
    lines += ["", "## About this step", "", f"- Last test run of the agent: {_tests(tests)}"]
    versions = ", ".join(f"{agent} version {number}" for agent, number in prompts.items())
    lines += [
        f"- Environment: {about.environment}",
        f"- Prompts: {versions or 'none'}",
        f"- [Run #{about.run_id} in CAM Fullstack Testing]({about.link}), started by {about.triggered_by}",
        "",
        "## How to review",
        "",
        "Merging approves this step, and the next one starts. Closing the merge request ends the run. "
        "For changes, leave comments here and request them in CAM Fullstack Testing, or edit the files on "
        "this branch yourself.",
    ]
    return "\n".join(lines) + "\n"


def describe_attempt(about: StepText, outputs: Sequence[tuple[str, str]]) -> str:
    """A comment for a merge request that exists already."""
    parts = [
        f"**{agent}**, attempt {about.attempt}:\n\n{harmless(_cut(output))}" for agent, output in outputs
    ]
    return "\n\n".join(parts)


def _one_line(path: str) -> str:
    """Agents choose these names, and a line break in one could start a line with a command."""
    return re.sub(r"[`\x00-\x1f\x7f\x85\u2028\u2029]", "?", path)


def _tests(tests: Mapping[str, Any] | None) -> str:
    if not tests:
        return "none"
    counts = ", ".join(
        f"{number} {name.replace('_', ' ')}" for name, number in tests.get("totals", {}).items() if number
    )
    return f"{tests.get('status')}" + (f" ({counts})" if counts else "")


def _cut(text: str) -> str:
    return text if len(text) <= _MAX_OUTPUT else f"{text[:_MAX_OUTPUT]}\n\n(cut; the rest is in output.md)"
