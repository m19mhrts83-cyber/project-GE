#!/bin/zsh
# 116「ディオに依頼」の係: 5 分ごと（動くのは 8〜21時だけ・時間外はスクリプトがすぐ終わる）→ jarvis_mail_action_dio.py worker --once
# （Slack のカードで押された依頼を Orca のボットへ渡す。送信はしない）
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PY="${JARVIS_PYTHON:-${HOME}/selenium_env/venv/bin/python}"
export PATH="/opt/homebrew/bin:/usr/local/bin:${HOME}/.local/bin:${PATH}"

cd "$REPO_DIR"
if [[ -f "${REPO_DIR}/.env.jarvis_private" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${REPO_DIR}/.env.jarvis_private"
  set +a
fi
# AI の鍵は使わない（案を考えるのは Orca のボット＝定額枠）
unset ANTHROPIC_API_KEY OPENAI_API_KEY GEMINI_API_KEY

exec "$PY" -u "${REPO_DIR}/scripts/jarvis_mail_action_dio.py" worker --once
