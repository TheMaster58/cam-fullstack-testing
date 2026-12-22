import asyncio
import shutil
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection

from app.config import Settings
from app.db import MIGRATIONS, Base, Database, include_object, migrate, migrations_current


async def tables(db: Database) -> set[str]:
    async with db.engine.connect() as conn:
        return set(await conn.run_sync(lambda c: inspect(c).get_table_names()))


async def test_migrate_creates_all_tables(empty_db: Database, settings: Settings) -> None:
    assert not await migrations_current(empty_db)
    await migrate(settings.database_url.get_secret_value())
    assert {"cam_agents", "cam_alembic_version", *Base.metadata.tables} <= await tables(empty_db)
    assert await migrations_current(empty_db)


async def test_migrating_at_the_same_time_and_again_is_harmless(
    empty_db: Database, settings: Settings
) -> None:
    url = settings.database_url.get_secret_value()
    await asyncio.gather(*(migrate(url) for _ in range(3)))
    await migrate(url)
    assert await migrations_current(empty_db)


async def test_models_and_migrations_agree(empty_db: Database, settings: Settings) -> None:
    await migrate(settings.database_url.get_secret_value())

    def differences(conn: Connection) -> list[object]:
        options = {"include_object": include_object, "compare_type": True}
        return list(compare_metadata(MigrationContext.configure(conn, opts=options), Base.metadata))

    async with empty_db.engine.connect() as conn:
        assert await conn.run_sync(differences) == []


async def test_the_session_does_not_commit_by_itself(empty_db: Database) -> None:
    async with empty_db.session() as session:
        await session.execute(text("CREATE TABLE forgotten (id int)"))
    assert "forgotten" not in await tables(empty_db)


REVISION = """
import sqlalchemy as sa
from alembic import op
revision, down_revision, branch_labels, depends_on = "0001", None, None, None
def upgrade():
    op.create_table("trial", sa.Column("agent_id", sa.Uuid, sa.ForeignKey("cam_agents.id")))
    {then}
"""


@pytest.fixture
def our_migration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A copy of our migrations folder with a single revision in it."""
    folder = tmp_path / "100% ours"
    shutil.copytree(MIGRATIONS, folder, ignore=shutil.ignore_patterns("0*.py", "__pycache__"))
    monkeypatch.setattr("app.db.MIGRATIONS", folder)
    return folder / "versions" / "0001_trial.py"


async def test_our_migrations_run_after_cams(
    empty_db: Database, settings: Settings, our_migration: Path
) -> None:
    our_migration.write_text(REVISION.format(then="pass"))
    url = settings.database_url.get_secret_value()
    await asyncio.gather(migrate(url), migrate(url))
    assert {"trial", "alembic_version", "cam_agents"} <= await tables(empty_db)
    assert await migrations_current(empty_db)


async def test_a_failed_migration_changes_nothing_and_can_be_repeated(
    empty_db: Database, settings: Settings, our_migration: Path
) -> None:
    url = settings.database_url.get_secret_value()
    our_migration.write_text(REVISION.format(then="raise RuntimeError('broken')"))
    with pytest.raises(RuntimeError, match="broken"):
        await migrate(url)
    assert "trial" not in await tables(empty_db)
    assert not await migrations_current(empty_db)

    our_migration.write_text(REVISION.format(then="pass"))
    await asyncio.wait_for(migrate(url), 20)  # would hang if the lock were still held
    assert "trial" in await tables(empty_db)
