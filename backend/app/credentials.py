"""Finds passwords and tokens in the settings of an MCP server, and what looks like a token anywhere."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from urllib.parse import parse_qsl, urlsplit

_PLACEHOLDER = re.compile(r"\$\{secret:[^}]*\}")
_FILLED_IN = "\ufffc"  # stands for a placeholder, whose own ':' would confuse the checks
_NAME = re.compile(r"(password|passwd|secret|token|key|authorization|cookie|credentials?)$", re.IGNORECASE)
TOKEN = re.compile(
    r"\b(gh[opsur]_|github_pat_|glpat-|sk-|xox[abeprs]-)[\w-]{10,}"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\beyJ[\w-]+\.[\w-]+\.[\w-]*"  # JSON Web Token
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
)
_VALUE = re.compile(TOKEN.pattern + r"|\b(Bearer|Basic)\s+\S{8,}")


def find_credentials(
    args: Sequence[str], url: str | None, env: Mapping[str, str], headers: Mapping[str, str]
) -> list[str]:
    """Where they are, in words. Never contains the values."""

    def problem(name: str, value: str) -> bool:
        typed = value.replace(_FILLED_IN, "")
        return bool(_VALUE.search(typed) or (value and typed == value and _NAME.search(name)))

    def mark(value: str) -> str:
        return _PLACEHOLDER.sub(_FILLED_IN, value)

    found = [f"the variable {name}" for name, value in env.items() if problem(name, mark(value))]
    found += [f"the header {name}" for name, value in headers.items() if problem(name, mark(value))]
    found += [f"argument {n}" for n, name, value in _named_args([*map(mark, args)]) if problem(name, value)]
    if url:
        parts = urlsplit(mark(url))
        login = f"{parts.username or ''}{parts.password or ''}".replace(_FILLED_IN, "")
        if login or problem("", mark(url)):
            found.append("the address")
        found += [f"{name} in the address" for name, value in parse_qsl(parts.query) if problem(name, value)]
    return list(dict.fromkeys(found))


def _named_args(args: Sequence[str]) -> Iterator[tuple[int, str, str]]:
    """Number, name and value: `--token=x`, `--token x`, `-e TOKEN=x` and `--header "X-Key: x"`."""
    option = ""  # the option before, if it had no value
    for number, arg in enumerate(args, start=1):
        name, separator, value = (
            re.split(r"([=:])", arg, maxsplit=1) if re.search("[=:]", arg) else (arg, "", "")
        )
        if separator:
            yield number, name, value.strip()
        if not arg.startswith("-"):
            yield number, option, arg
        option = arg if arg.startswith("-") and not separator else ""
