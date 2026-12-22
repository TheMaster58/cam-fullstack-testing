"""Database access and migrations. Whoever opens a session commits it; helpers never do."""

from __future__ import annotations

import asyncio
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any

import cam
from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import MetaData, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase

MIGRATIONS = Path(__file__).parent.parent / "migrations"
_MIGRATION_LOCK = 7_281_001  # any number that nothing else in this database uses


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=cam.Base.metadata.naming_convention)
    # Read server-generated values back after UPDATE; loading them later fails in async code.
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012


class Database:
    def __init__(self, url: str) -> None:
        self.engine = cam.create_engine(url)
        self._sessions = cam.sessionmaker(self.engine)

    def session(self) -> AsyncSession:
        """Use as `async with db.session() as session:`. Nothing is saved without a commit."""
        return self._sessions()

    def begin(self) -> AbstractAsyncContextManager[AsyncSession]:
        """A session that commits at the end, or rolls back after an error."""
        return self._sessions.begin()

    async def dispose(self) -> None:
        await self.engine.dispose()


def include_object(obj: Any, name: str | None, type_: str, reflected: bool, compare_to: Any) -> bool:
    """CAM's tables live in the same database but have their own migrations."""
    table = name if type_ == "table" else getattr(getattr(obj, "table", None), "name", None)
    return table is None or not table.startswith("cam_")


async def migrate(database_url: str) -> None:
    """Bring CAM's tables and ours up to date. Safe when several containers start together."""
    db = Database(database_url)
    try:
        async with db.engine.connect() as conn:
            lock = {"id": _MIGRATION_LOCK}
            await conn.execute(text("SELECT pg_advisory_lock(:id)"), lock)
            try:
                await cam.migrate.upgrade_async(database_url)  # first: our tables refer to CAM's
                await conn.run_sync(_upgrade)
                await conn.commit()
            finally:
                await conn.rollback()
                await conn.execute(text("SELECT pg_advisory_unlock(:id)"), lock)
    finally:
        await db.dispose()


async def migrations_current(db: Database) -> bool:
    cam_head, our_head = await asyncio.to_thread(_heads)

    def check(conn: Connection) -> bool:
        def revision(version_table: str) -> str | None:
            return MigrationContext.configure(
                conn, opts={"version_table": version_table}
            ).get_current_revision()

        return revision("cam_alembic_version") == cam_head and revision("alembic_version") == our_head

    async with db.engine.connect() as conn:
        return await conn.run_sync(check)


def _heads() -> tuple[str, str | None]:
    return cam.migrate.head(), ScriptDirectory.from_config(alembic_config()).get_current_head()


def alembic_config(connection: Connection | None = None) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS).replace("%", "%%"))
    config.attributes["connection"] = connection
    return config


def _upgrade(connection: Connection) -> None:
    command.upgrade(alembic_config(connection), "head")
