#!/bin/bash
# Isolated new job; never source a shell env file or use a shared outbox.
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PY="${JARVIS_PYTHON_MAC:-${HOME}/selenium_env/venv/bin/python}"
export PATH="/opt/homebrew/bin:/usr/local/bin:${PATH}"
cd "$REPO_DIR"
args=()
if [[ -f "${HOME}/git-repos/config/item746.private.json" ]]; then
  args+=(--config "${HOME}/git-repos/config/item746.private.json")
fi
if [[ "$1" == rakumachi ]]; then
  slot="$(TZ=Asia/Tokyo date +%H:%M)"
  # launchd may wake late; only current due slot, do not fabricate the previous slots.
  case "$slot" in
    09:3[1-9]|09:[45]*) slot=09:31 ;;
    11:3[1-9]|11:[45]*) slot=11:31 ;;
    13:3[1-9]|13:[45]*) slot=13:31 ;;
    15:3[1-9]|15:[45]*) slot=15:31 ;;
    17:3[1-9]|17:[45]*) slot=17:31 ;;
    *) exit 1 ;;
  esac
  exec "$PY" scripts/jarvis_item746_shadow.py rakumachi --slot "$slot" "${args[@]}"
fi
exec "$PY" scripts/jarvis_item746_shadow.py "$1" "${args[@]}"
