"""CAM in this process: set up when the app or the worker starts, and shut down with it."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import cam

from app import tools
from app.config import Settings


@asynccontextmanager
async def running_cam(settings: Settings) -> AsyncIterator[cam.DbSecretBackend]:
    """Copilot itself is only started when the first agent runs."""
    assert tools  # importing it registers our tools
    cam.configure(secret_keys=settings.cam_secret_key.get_secret_value())
    try:
        yield cam.secret_backend()
    finally:
        await cam.shutdown()
