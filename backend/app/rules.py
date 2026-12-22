"""What agents may change. Checked before anything is pushed."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from posixpath import dirname, join, normpath

from app.credentials import TOKEN
from app.git_host.repo import Change
from app.redact import Redactor

__all__ = ["Change", "allowed", "check_changes", "check_links", "find_secrets"]


def allowed(path: str, product: str, *step_dirs: str) -> bool:
    folder = f"products/{product}/"
    if path.startswith(f"{folder}runs/"):  # what other steps have written stays as it was reviewed
        return any(path.startswith(f"{own}/") for own in step_dirs)
    return path.startswith(folder)


def check_changes(changed: Mapping[str, str], product: str, *step_dirs: str) -> list[str]:
    where = f"products/{product}/ (but not its runs/) and {', '.join(f'{own}/' for own in step_dirs)}"
    return [
        f"{path} was {change}, but only files in {where} may change"
        for path, change in changed.items()
        if not allowed(path, product, *step_dirs)
    ]


def check_links(changes: Iterable[Change], product: str, *step_dirs: str) -> list[str]:
    """Links to other places could make somebody else's program read or change files there."""
    problems = []
    for change in changes:
        if change.link is None:
            continue
        target = normpath(join(dirname(change.path), change.link))
        if not change.link or re.search(r"[\\:]", target) or not allowed(target, product, *step_dirs):
            problems.append(f"{change.path} is a link to a place outside of products/{product}/")
    return problems


def find_secrets(diff: str, known: Iterable[str]) -> list[str]:
    """File and line of added secrets, never the value. `diff` is from `Worktree.diff`."""
    redact = Redactor(known)
    problems = []
    for path, number, line in _added_lines(diff):
        if redact(line) != line:
            problems.append(f"{path}, line {number}: contains a password or token of the tests")
        elif TOKEN.search(line):
            problems.append(f"{path}, line {number}: contains something that looks like a token or a key")
    return problems


def _added_lines(diff: str) -> Iterator[tuple[str, int, str]]:
    path, number, removed, added = "", 0, 0, 0
    for line in diff.split("\n"):
        if removed or added:  # inside of a hunk, where a line can look like a header
            if line.startswith("-"):
                removed -= 1
            elif line.startswith("+"):
                yield path, number, line[1:]
                number, added = number + 1, added - 1
        elif line.startswith("+++ "):
            path = line[4:].rstrip("\t").strip('"').removeprefix("b/")
        elif found := re.match(r"@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line):
            removed, number, added = int(found[1] or 1), int(found[2]), int(found[3] or 1)
