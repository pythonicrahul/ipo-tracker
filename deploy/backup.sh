#!/usr/bin/env bash
# Nightly copy of the database; keeps 14. Restore: gunzip is not needed, see the README.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."
mkdir -p backups
f="backups/ipo-$(date +%F).gz"
sudo docker compose exec -T mongo mongodump -d ipo --archive --gzip --quiet > "$f.part"
[[ -s "$f.part" ]] && mv "$f.part" "$f"
ls -1t backups/ipo-*.gz | tail -n +15 | xargs -r rm --
