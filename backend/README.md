# Backend

FastAPI app and workers. Workers run in Docker (`docker compose up --build` in the main folder); the API can also run directly:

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

Some tests need more and only run when asked for:
- `uv run pytest -m gitlab`: the local GitLab ([setup](../docs/GITLAB_SETUP.md))
- `uv run pytest -m image`: `docker compose build worker-tests` before it; checks that test code cannot reach our secrets, and the browser of the agents
- `uv run pytest -m containers`: `docker compose build` before it; starts a copy of the app with its own data and restarts every container during runs; some minutes
- `uv run pytest -m live`: an agent writes tests with the real Copilot, using your Copilot login; about a minute and a few requests

## A new encryption key

Secrets and the GitHub tokens of users are encrypted with `CAM_SECRET_KEY`. To replace the key:

1. Put a new key in front of the old one, separated by a comma, and restart the API and all workers.
2. `docker compose run --rm api python -m app.scripts.rotate_keys` (or `uv run python -m app.scripts.rotate_keys`)
3. Remove the old key and restart them again.

Backups of the database that are older than this still need the old key.

## Agents

The pipeline `bdd-test-writer` with its agents, prompts and skills comes from [`seed/`](seed/):

```
docker compose run --rm api python -m app.scripts.seed   # or: uv run python -m app.scripts.seed
```

Repeat it after an update. It creates what is missing, never changes what exists, and shows where that differs.

After changing `app/models.py`: `uv run python -m app.scripts.new_migration "what changed"`, then review the file it writes.
