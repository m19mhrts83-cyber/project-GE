#!/bin/zsh
# 依頼デッキ（アイテム492）: Orca のアイテム＋動いている物件 → ~/.jarvis_state/request_deck/deck.json（5分おき・AI なし・読むだけ）
# 標準出力には件数だけ（物件名・金額・題は deck.json にだけ書く）。
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"
# orca（ボット名を読む）は Orca.app の中にある（launchd の PATH には入らない）
export PATH="/Applications/Orca.app/Contents/Resources/bin:${HOME}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
ENV_FILE="${REQUEST_DECK_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}"
if [[ -f "$ENV_FILE" ]]; then
  emulate -R sh -c "set -a; . '${ENV_FILE}'; set +a" 2>/dev/null || true
fi
PY="${JARVIS_PYTHON:-/Users/matsunomasaharu2/selenium_env/venv/bin/python}"
[[ -x "$PY" ]] || PY="$(command -v python3)"
echo "# $(date '+%Y-%m-%d %H:%M:%S')"
# 0=全部読めた 2=一部だけ（前回の値も無い）1=書き出し失敗
exec "$PY" "$REPO_DIR/scripts/request_deck_export.py"
