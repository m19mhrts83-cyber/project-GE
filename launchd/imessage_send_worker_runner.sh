#!/bin/zsh
# iMessage 送信係: KeepAlive 常駐 → jarvis_imessage_send_worker.py（Slack の［📤 iMessageで送る］で積まれた1通を送る）
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PY="${HOME}/selenium_env/venv/bin/python"
export PATH="/opt/homebrew/bin:/usr/local/bin:${PATH}"

cd "$REPO_DIR"
if [[ -f "${REPO_DIR}/.env.jarvis_private" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${REPO_DIR}/.env.jarvis_private"
  set +a
fi
# AI の鍵は使わない
unset ANTHROPIC_API_KEY OPENAI_API_KEY GEMINI_API_KEY

exec "$PY" -u "${REPO_DIR}/scripts/jarvis_imessage_send_worker.py"
