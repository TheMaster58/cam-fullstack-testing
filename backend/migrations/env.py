"""Alembic environment. Always gets an open connection from app.db or app.scripts.new_migration."""

from alembic import context

import app.models  # noqa: F401  (registers the tables)
from app.db import Base, include_object

connection = context.config.attributes["connection"]
if connection is None:
    raise RuntimeError(
        "Use app.db.migrate() or `python -m app.scripts.new_migration`, not the alembic command"
    )
context.configure(
    connection=connection,
    target_metadata=Base.metadata,
    include_object=include_object,
    compare_type=True,
)
with context.begin_transaction():
    context.run_migrations()
