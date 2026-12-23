#!/usr/bin/env bash
# Saves the database in a file: deploy/backup.sh [folder]
# Secrets in it are encrypted with CAM_SECRET_KEY, so keep that key too, but somewhere else.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
folder=${1:-backups}
mkdir -p "$folder"
file="$folder/app-$(date -u +%Y%m%d-%H%M%S).dump"
trap 'rm -f "$file.part"' EXIT
docker compose exec -T postgres pg_dump -U postgres --format=custom app >"$file.part"
docker compose exec -T postgres pg_restore -f /dev/null <"$file.part" # can all of it be read?
mv "$file.part" "$file"
find "$folder" -maxdepth 1 -name 'app-*.dump' -mtime "+${KEEP_DAYS:-30}" -delete
echo "$file"
