#!/usr/bin/env bash
# Update the VM to one commit of main and restart the API and the worker (D-043).
# GitHub Actions runs it over SSH with a key that can run nothing else, and asks for the
# commit whose CI passed (it arrives in $SSH_ORIGINAL_COMMAND). By hand: `./deploy.sh [sha]`,
# without a sha the latest main.
# It never restarts the worker during a cycle: that would leave the cycle half done.
set -euo pipefail
cd "$(dirname "$0")"

WAIT_SECONDS=$((30 * 60)) # longer than a cycle's 20-minute limit

# Prints "busy" while a cycle started less than 25 minutes ago is still running. An older
# "running" cycle was cut off (the alarm stops a cycle at 20 minutes): it blocks nothing.
cycle_state() {
  if [ -z "$(docker compose ps --quiet --status running worker)" ]; then
    echo idle
    return
  fi
  docker compose exec -T worker python -c '
from datetime import UTC, datetime, timedelta
from kelly.journal.queries import latest_cycle_id, load_cycle, make_engine
from kelly.settings import get_settings

engine = make_engine(get_settings().database_url)
try:
    cycle = load_cycle(engine, latest_cycle_id(engine))
except LookupError:
    print("idle")
else:
    recent = datetime.now(UTC) - cycle.started_at < timedelta(minutes=25)
    print("busy" if cycle.status == "running" and recent else "idle")
'
}

# The whole script is read before it runs: `git merge` below may rewrite this file, and
# bash would otherwise go on reading the new version from the middle.
main() {
  local target=${SSH_ORIGINAL_COMMAND:-${1:-}}
  git fetch --quiet origin main
  if [ -z "$target" ]; then
    target=$(git rev-parse origin/main)
  elif ! [[ "$target" =~ ^[0-9a-f]{40}$ ]]; then
    echo "not a full commit sha: $target" >&2
    exit 2
  elif ! git merge-base --is-ancestor "$target" origin/main 2>/dev/null; then
    echo "$target is not on main" >&2
    exit 2
  fi
  # A newer deploy may already have gone past this commit: never go back.
  if git merge-base --is-ancestor "$target" HEAD; then
    echo "already at $(git rev-parse --short HEAD), which includes ${target:0:7}"
    exit 0
  fi
  git merge --ff-only --quiet "$target"
  echo "updated to $(git log --oneline -1)"

  # Build while the old containers still run: a cycle can go on during the build.
  docker compose build --quiet

  local waited=0 state
  while true; do
    state=$(cycle_state) # if the check itself fails, set -e stops before any restart
    [ "$state" = idle ] && break
    if [ "$waited" -ge "$WAIT_SECONDS" ]; then
      echo "a cycle is still running after ${WAIT_SECONDS} s: not restarting" >&2
      exit 1
    fi
    echo "a cycle is running: waiting"
    sleep 60
    waited=$((waited + 60))
  done

  docker compose up -d
  docker image prune --force >/dev/null # the previous image: about 1.8 GB each
  docker compose ps --format "{{.Service}} {{.Status}}"
}

main "$@"
exit
