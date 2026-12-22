"""Write a migration for what changed in app/models.py:

uv run python -m app.scripts.new_migration "add users"
"""

import asyncio
import sys

from alembic import command
from sqlalchemy.engine import Connection

from app.config import get_settings
from app.db import MIGRATIONS, Database, alembic_config, migrate


async def main(message: str) -> None:
    url = get_settings().database_url.get_secret_value()
    await migrate(url)
    number = len(list((MIGRATIONS / "versions").glob("*.py"))) + 1

    def create(connection: Connection) -> None:
        command.revision(alembic_config(connection), message, autogenerate=True, rev_id=f"{number:04}")

    db = Database(url)
    try:
        async with db.engine.connect() as conn:
            await conn.run_sync(create)
    finally:
        await db.dispose()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
