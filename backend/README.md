# Backend

FastAPI app. The workers follow in Phase 4 of the [implementation plan](../IMPLEMENTATION_PLAN.md).

Needs Python 3.12, `uv`, Postgres 15 or newer and Redis.

```
uv sync
cp .env.example .env                                  # fill it in
uv run python -m app.scripts.create_dbs               # creates the databases named in .env
uv run uvicorn app.main:create_app --factory --reload # updates the tables, then serves /api
```

- Health: http://localhost:8000/api/health
- API documentation: http://localhost:8000/api/docs

Before a commit:

```
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
```

After changing `app/models.py`: `uv run python -m app.scripts.new_migration "what changed"`, then review the file it writes.
