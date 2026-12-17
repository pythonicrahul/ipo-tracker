#!/usr/bin/env bash
# Nightly copy of the database; keeps two weeks. To restore, see the README.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."
mkdir -p backups
f="backups/ipo-$(date +%F).gz"
# shellcheck disable=SC2024  # the file should belong to this user, not root
sudo docker compose exec -T mongo mongodump -d ipo --archive --gzip --quiet > "$f.part"
[[ -s "$f.part" ]] && mv "$f.part" "$f"
find backups -name 'ipo-*.gz' -mtime +14 -delete
