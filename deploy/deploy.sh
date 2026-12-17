#!/usr/bin/env bash
# Deploys one commit of main. GitHub Actions can run this script and nothing else on the server:
# its key is tied to it in ~/.ssh/authorized_keys. Input: the commit as the SSH command; on stdin a
# short-lived registry token, then NAME=value lines for the settings in ACCEPT. Rolls back if the new
# version is not healthy.
set -euo pipefail

ACCEPT=" GEMINI_API_KEY GROQ_API_KEY "      # the only settings GitHub may change

main() {
  local sha="${SSH_ORIGINAL_COMMAND:-${1:-}}" token="" old
  [[ "$sha" =~ ^[0-9a-f]{40}$ ]] || { echo "expected a commit id"; exit 2; }
  cd "$(dirname "$(readlink -f "$0")")/.."
  exec 9>/tmp/ipo-deploy.lock; flock -w 300 9
  IFS= read -r -t 10 token || true
  local line
  while IFS= read -r -t 10 line; do set_secret "${line%%=*}" "${line#*=}"; done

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

# "unset" leaves the server's value alone; "remove" clears it. Never prints a value.
set_secret() {
  local name="$1" value="$2"
  [[ "$ACCEPT" == *" $name "* ]] || return 0
  [[ "$value" == unset || -z "$value" ]] && return 0
  [[ "$value" == remove ]] && value=""
  [[ "$value" =~ ^[A-Za-z0-9._-]*$ && ${#value} -le 300 ]] || { echo "$name has unexpected characters, ignored"; return 0; }
  grep -v "^$name=" .env > .env.new || true
  echo "$name=$value" >> .env.new
  chmod 600 .env.new && mv .env.new .env
  echo "$name updated"
}

start() {
  git checkout -q --detach "$1" || return 1
  sed -i "s/^IMAGE_TAG=.*/IMAGE_TAG=$1/" .env
  sudo docker compose pull -q </dev/null >/dev/null 2>&1 || { echo "could not pull images"; return 1; }
  sudo docker compose up -d --no-build --remove-orphans --wait --wait-timeout 180 </dev/null >/dev/null 2>&1
}

main "$@"; exit
