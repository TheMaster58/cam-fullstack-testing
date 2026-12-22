"""Checks tag expressions, such as `@smoke and not (@slow or @manual)`, before a run needs them."""

from __future__ import annotations

import re

_TOKEN = re.compile(r"\s*(@[\w.:/-]+|\(|\)|and\b|or\b|not\b)", re.ASCII)


def check_tags(text: str) -> None:
    """Raises ValueError. Empty means all scenarios."""
    if not text:
        return
    tokens, end = [], 0
    if "\n" in text or "\r" in text:
        raise ValueError("the tag expression must be a single line")
    while text[end:].strip():
        match = _TOKEN.match(text, end)
        if match is None:
            raise ValueError(
                f"the tag expression has a problem at {text[end:].strip()[:30]!r}: tags look like @smoke"
            )
        tokens.append(match[1])
        end = match.end()
    depth, need_operand = 0, True
    for token in tokens:
        if token.startswith("@"):
            fits, need_operand = need_operand, False
        elif token == "not":
            fits = need_operand
        elif token == "(":
            fits, depth = need_operand, depth + 1
        elif token == ")":
            fits, depth = not need_operand and depth > 0, depth - 1
        else:
            fits, need_operand = not need_operand, True
        if not fits:
            raise ValueError(f"the tag expression has a problem at {token!r}")
    if need_operand or depth:
        raise ValueError("the tag expression is not complete")
