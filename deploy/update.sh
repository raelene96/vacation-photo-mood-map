#!/usr/bin/env bash
# Backs up, gets the newest merged version, rebuilds and restarts.
set -euo pipefail
# Everything is inside a function because git may replace this file while it runs.
main() {
  cd "$(dirname "${BASH_SOURCE[0]}")/.."
  bash deploy/backup.sh
  before="$(git rev-parse HEAD)"
  git switch main
  git pull --ff-only
  bash deploy/build.sh
  sudo systemctl restart moodmap.service
  if ! bash deploy/wait.sh; then
    echo "To go back: git switch --detach $before && bash deploy/build.sh && sudo systemctl restart moodmap"
    exit 1
  fi
}
main "$@"
exit
