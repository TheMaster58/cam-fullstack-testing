"""Create the databases named in .env if they are missing: uv run python -m app.scripts.create_dbs"""

import asyncio
import os

import asyncpg  # type: ignore[import-untyped]
from dotenv import load_dotenv
from sqlalchemy.engine import make_url

from app.config import ENV_FILE


async def ensure(url: str) -> None:
    parsed = make_url(url)
    conn = await asyncpg.connect(
        host=parsed.host,
        port=parsed.port or 5432,
        user=parsed.username,
        password=parsed.password,
        database="postgres",
    )
    try:
        if await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", parsed.database):
            print(f"exists:  {parsed.database}")
        else:
            await conn.execute(f'CREATE DATABASE "{parsed.database}"')
            print(f"created: {parsed.database}")
    finally:
        await conn.close()


async def main() -> None:
    load_dotenv(ENV_FILE)
    for name in ("DATABASE_URL", "TEST_DATABASE_URL"):
        await ensure(os.environ[name])


if __name__ == "__main__":
    asyncio.run(main())
