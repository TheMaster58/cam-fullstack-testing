#!/usr/bin/env bash
# Replaces the database with a backup: deploy/restore.sh backups/app-....dump
# The present one is kept as `app_before_restore`, until the next time.
set -euo pipefail
file=$(realpath "${1:?Which file? For example: deploy/restore.sh backups/app-20270101-020000.dump}")
cd "$(dirname "$0")/.."
in_postgres() { docker compose exec -T postgres "$@"; }
in_postgres dropdb -U postgres --if-exists app_new
in_postgres createdb -U postgres app_new
in_postgres pg_restore -U postgres -d app_new --exit-on-error <"$file"
# Only now, since the backup can be read
docker compose stop api worker-tests worker-agents
trap 'docker compose up -d --wait' EXIT # also if something goes wrong
in_postgres psql -U postgres -qX -v ON_ERROR_STOP=1 \
  -c "DROP DATABASE IF EXISTS app_before_restore" \
  -c "ALTER DATABASE app RENAME TO app_before_restore" \
  -c "ALTER DATABASE app_new RENAME TO app"
echo "Restored. The database from before is still there as app_before_restore. Starting the app..."
