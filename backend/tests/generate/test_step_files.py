import re

import pytest

from app.step_files import StepText, describe, harmless, hide_tokens

ABOUT = StepText(7, 2, 3, "writer", 1, "Smoke", "orders", "QA", "bdd", "ada", "http://app/runs/7")
COMMAND = re.compile(r"(?m)^\s*/\w")  # what GitLab would carry out


@pytest.mark.parametrize(
    "text", ["/merge", "a\n/merge", "a\n  /approve", "a\r\n/close", "> /merge", "- /merge"]
)
def test_commands_for_gitlab_do_nothing(text: str) -> None:
    assert not COMMAND.search(harmless(text))


def test_nobody_is_notified() -> None:
    assert "@ada" not in harmless("Thanks @ada") and "@smoke" not in harmless("(@smoke)")


def test_description() -> None:
    changed = {"products/orders/a`\n/merge\n.md": "added", **{f"f{n}": "added" for n in range(200)}}
    tests = {"status": "failed", "totals": {"passed": 2, "failed": 1, "skipped": 0}}
    text = describe(ABOUT, [("writer", "Done\n/merge")], changed, tests, {"writer": 4})
    assert not COMMAND.search(text)
    assert "failed (2 passed, 1 failed)" in text and "writer version 4" in text and "101 more" in text
    assert "http://app/runs/7" in text


def test_tokens() -> None:
    assert hide_tokens("It is ghp_0123456789abcdefghij.") == "It is ***."
