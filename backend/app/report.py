"""What Playwright leaves behind: its JSON report, and files. Test code can change both: do not trust them."""

from __future__ import annotations

import os
import re
import shutil
import stat
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.models import ResultStatus
from app.redact import Redactor

_MAX_MESSAGE = 10_000
_MAX_BYTES = 1_000_000_000  # per run
_TEXT = {".json", ".xml", ".md", ".txt"}
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_STATUS = {
    "expected": ResultStatus.passed,
    "unexpected": ResultStatus.failed,
    "flaky": ResultStatus.flaky,
    "skipped": ResultStatus.skipped,
}


@dataclass
class ScenarioResult:
    project: str
    feature_path: str
    feature_name: str
    scenario_name: str
    status: ResultStatus
    duration_ms: int = 0
    retries: int = 0
    tags: list[str] = field(default_factory=list)
    failed_step: str | None = None
    error_message: str | None = None
    attachments: list[dict[str, str]] = field(default_factory=list)


def parse_report(report: dict[str, Any], output: Path) -> list[ScenarioResult]:
    """`output` is the folder that attachments are in. Others are left out."""
    found = []
    for file in report["suites"]:
        for feature in file.get("suites", []):
            for parents, spec in _specs(feature, []):
                for test in spec["tests"]:
                    path = file["file"].removesuffix(".spec.js")
                    found.append(
                        _result(path, feature["title"], [*parents, spec["title"]], spec, test, output)
                    )
    return found


def _specs(suite: dict[str, Any], parents: list[str]) -> Iterable[tuple[list[str], dict[str, Any]]]:
    for spec in suite.get("specs", []):
        yield parents, spec
    for child in suite.get("suites", []):
        title = child["title"]
        # An outline with placeholders in its name; its examples have the whole name.
        yield from _specs(child, parents if "<" in title else [*parents, title])


def _result(
    path: str, feature: str, names: list[str], spec: dict[str, Any], test: dict[str, Any], output: Path
) -> ScenarioResult:
    attempts = test["results"]
    result = ScenarioResult(
        project=test["projectName"],
        feature_path=path,
        feature_name=feature,
        scenario_name=" > ".join(names),
        status=_STATUS[test["status"]],
        duration_ms=round(sum(a["duration"] for a in attempts)),
        retries=max(len(attempts) - 1, 0),
        tags=[f"@{tag.removeprefix('@')}" for tag in spec["tags"]],
    )
    if not attempts or attempts[-1]["status"] == "interrupted":
        result.status = ResultStatus.not_run
    failures = [a for a in attempts if a["errors"]]
    if failures and result.status in (ResultStatus.failed, ResultStatus.flaky):
        last = failures[-1]
        result.failed_step = next((s["title"] for s in last.get("steps", []) if s.get("error")), None)
        messages = [_ANSI.sub("", e.get("message") or "") for e in last["errors"]]
        result.error_message = _cut("\n\n".join(messages))
        result.attachments = [a for a in (_attachment(a, output) for a in last["attachments"]) if a]
    return result


def _attachment(attachment: dict[str, Any], output: Path) -> dict[str, str] | None:
    if not attachment.get("path"):
        return None  # small texts, which are in the HTML report
    path = Path(os.path.normpath(attachment["path"]))
    if not path.is_relative_to(output):
        return None
    return {
        "name": attachment["name"],
        "content_type": attachment["contentType"],
        "path": path.relative_to(output).as_posix(),
    }


def from_progress(events: Iterable[dict[str, Any]]) -> list[ScenarioResult]:
    """What is known when Playwright was stopped before it wrote its report."""
    found = []
    for event in events:
        if event["type"] == "test.end":
            feature, _, scenario = str(event.get("title")).partition(" > ")
            try:
                status = ResultStatus(str(event.get("status")))
                duration = round(event.get("duration_ms") or 0)
            except (TypeError, ValueError):
                continue
            found.append(ScenarioResult("", "", feature, scenario, status, duration))
    return found


def _cut(text: str) -> str:
    return text if len(text) <= _MAX_MESSAGE else text[:_MAX_MESSAGE] + "\n(cut off)"


def collect(source: Path, target: Path, redact: Redactor) -> None:
    """Copies the files of a run to where people can open them. Links could lead to our own files."""
    target.mkdir(parents=True, exist_ok=True)
    left = _MAX_BYTES
    for folder, folders, files in os.walk(source):
        folders[:] = [name for name in folders if not _is_link(Path(folder, name))]
        for name in files:
            file = Path(folder, name)
            info = file.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1 or info.st_size > left:
                continue
            left -= info.st_size
            copy = target / file.relative_to(source)
            copy.parent.mkdir(parents=True, exist_ok=True)
            if file.suffix in _TEXT:
                text = file.read_text("utf-8", "replace")
                copy.write_text(redact(text), "utf-8", newline="")
            else:
                shutil.copyfile(file, copy, follow_symlinks=False)


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()
