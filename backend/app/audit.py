"""The audit log: who changed the configuration, secrets and roles."""

from __future__ import annotations

from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditEntry, User


def record(
    session: AsyncSession,
    user: User,
    action: Literal["created", "changed", "deleted"],
    kind: str,
    name: str,
    details: str = "",
) -> None:
    """Saved together with the change itself, by the caller's commit. Never pass the value of a secret."""
    entry = AuditEntry(user_id=user.id, user_login=user.login, action=action, kind=kind, name=name)
    entry.details = details
    session.add(entry)
