#!/usr/bin/env bash
# Saves the database, photos and settings to ~/moodmap-backups and keeps the newest 14.
set -euo pipefail
umask 077
cd "$(dirname "${BASH_SOURCE[0]}")/../backend"
target="${BACKUP_DIR:-$HOME/moodmap-backups}/$(date +%Y%m%d-%H%M%S)"
mkdir -p "$target"
setting() { .venv/bin/python -c 'import os, sys; from dotenv import load_dotenv; load_dotenv(".env"); print(os.getenv(sys.argv[1]) or sys.argv[2])' "$1" "$2"; }
pg_dump --no-owner --format=custom --file="$target/database.dump" \
  "$(setting DATABASE_URL postgresql://moodmap:moodmap@localhost:5432/moodmap)"
photos="$(setting PHOTO_DIR data/photos)"
if [ -d "$photos" ]; then tar -czf "$target/photos.tgz" -C "$photos" .; fi
cp .env "$target/settings.env"
find "$(dirname "$target")" -mindepth 1 -maxdepth 1 -type d -name '20*' | sort | head -n -14 | xargs -r rm -rf
echo "Backed up to $target"
