"""Logs with the run and step they belong to: as text for people, or one JSON object per line."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Literal

_about: ContextVar[dict[str, int] | None] = ContextVar("about", default=None)


@contextmanager
def about(**numbers: int) -> Iterator[None]:
    """`with about(run=7):` everything logged inside gets this number, also in tasks and threads."""
    token = _about.set((_about.get() or {}) | numbers)
    try:
        yield
    finally:
        _about.reset(token)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            **(_about.get() or {}),
        }
        if record.exc_info:
            entry["error"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False)


class _TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        numbers = " ".join(f"{name} {number}" for name, number in (_about.get() or {}).items())
        return super().format(record) + (f" [{numbers}]" if numbers else "")


def setup(style: Literal["text", "json"]) -> None:
    """For the whole process, with the logs of the web server."""
    text = _TextFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter() if style == "json" else text)
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs every address with its query
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers, logger.propagate = [], True
    hide_keys()


def hide_keys() -> None:
    """Some addresses contain a key that signs somebody in or opens a report."""
    logger = logging.getLogger("uvicorn.access")
    if _hide not in logger.filters:
        logger.addFilter(_hide)


def _hide(record: logging.LogRecord) -> bool:
    if isinstance(record.args, tuple) and len(record.args) == 5:
        client, method, path, *rest = record.args
        path = re.sub(r"^(/api/auth/[^?]*\?).*", r"\1***", str(path))
        path = re.sub(r"^(/api/runs/\d+/report/)[^/?]+", r"\1***", path)
        record.args = (client, method, path, *rest)
    return True
