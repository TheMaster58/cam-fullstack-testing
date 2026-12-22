"""Removes secret values from texts before they are stored or shown."""

from __future__ import annotations

import html
import json
from collections.abc import Iterable

_SHORTEST = 4  # replacing "a" everywhere would make the text unreadable


class Redactor:
    def __init__(self, values: Iterable[str] = ()) -> None:
        self._values: set[str] = set()
        self._ordered: list[str] = []
        self.add(*values)

    def add(self, *values: str) -> None:
        for value in values:
            # Logs come line by line, and keys have several lines.
            for part in {value, *(line.strip() for line in value.splitlines())}:
                if len(part) >= _SHORTEST:
                    in_json = json.dumps(part)[1:-1], json.dumps(part, ensure_ascii=False)[1:-1]
                    self._values |= {part, *in_json, html.escape(part), html.escape(part, quote=False)}
        self._ordered = sorted(self._values, key=len, reverse=True)  # some contain others

    def __call__(self, text: str) -> str:
        for value in self._ordered:
            text = text.replace(value, "***")
        return text
