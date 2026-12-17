#!/usr/bin/env bash
# Deploys one commit of main. GitHub Actions can run this script and nothing else on the server:
# its key is tied to it in ~/.ssh/authorized_keys. Input: the commit as the SSH command, and a
# short-lived registry token on stdin. Rolls back if the new version is not healthy.
set -euo pipefail

main() {
  local sha="${SSH_ORIGINAL_COMMAND:-${1:-}}" token="" old
  [[ "$sha" =~ ^[0-9a-f]{40}$ ]] || { echo "expected a commit id"; exit 2; }
  cd "$(dirname "$(readlink -f "$0")")/.."
  exec 9>/tmp/ipo-deploy.lock; flock -w 300 9
  IFS= read -r -t 10 token || true

  old="$(git rev-parse HEAD)"
  git fetch -q origin main
  git merge-base --is-ancestor "$sha" origin/main || { echo "commit is not on main"; exit 2; }

  if [[ -n "$token" ]]; then
    printf %s "$token" | sudo docker login ghcr.io -u deploy --password-stdin >/dev/null 2>&1
    trap 'sudo docker logout ghcr.io >/dev/null 2>&1 || true' EXIT
  fi

  if start "$sha"; then
    echo "deployed ${sha:0:7}"
    sudo docker image prune -af --filter until=72h >/dev/null 2>&1 || true
  else
    echo "new version is not healthy, going back to ${old:0:7}"
    start "$old" || echo "rollback also failed"
    exit 1
  fi
}

start() {
  git checkout -q --detach "$1" || return 1
  sed -i "s/^IMAGE_TAG=.*/IMAGE_TAG=$1/" .env
  sudo docker compose pull -q </dev/null >/dev/null 2>&1 || { echo "could not pull images"; return 1; }
  sudo docker compose up -d --no-build --remove-orphans --wait --wait-timeout 180 </dev/null >/dev/null 2>&1
}

main "$@"; exit
