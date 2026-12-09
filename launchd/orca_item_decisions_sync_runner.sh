#!/bin/zsh
# Orca アイテムの「松野さんの答え」→ owner_decisions（30分おき・AI なし・足すだけ）
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"
export PATH="/Applications/Orca.app/Contents/Resources/bin:${HOME}/.local/bin:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin"
set -a
# shellcheck disable=SC1091
source "$REPO_DIR/.env.jarvis_private"
set +a
PY="${JARVIS_PYTHON:-/Users/matsunomasaharu2/selenium_env/venv/bin/python}"
echo "# $(date '+%Y-%m-%d %H:%M:%S')"
exec "$PY" "$REPO_DIR/scripts/jarvis_orca_item_decisions_sync.py" --apply
