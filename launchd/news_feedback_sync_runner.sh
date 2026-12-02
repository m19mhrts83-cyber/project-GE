#!/bin/zsh
# Jarvis: #news の番頭さんニュースへの松野さんの 👍/👎 を記録し、興味要約を更新（毎日 21:30・AI なし）
# 夜のニュース（22:30）の前に、前日までの評価を要約へ反映する。Slack へは投稿しない（読むだけ）。
# 正本: docs/AIエージェントチーム/57_ニュース配信_Webhook評価_20261108.md
set -uo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PY="${HOME}/selenium_env/venv/bin/python"
LOG_DIR="${HOME}/Library/Logs/jarvis_news_feedback"
mkdir -p "$LOG_DIR"
STAMP="$(date +%Y%m%d_%H%M%S)"
LOG="${LOG_DIR}/sync_${STAMP}.log"

cd "$REPO_DIR"
if [[ -f "${REPO_DIR}/.env.jarvis_private" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${REPO_DIR}/.env.jarvis_private" 2>>"${LOG_DIR}/env_source.err.log"
  set +a
fi

{
  echo "# start $(date '+%Y-%m-%d %H:%M:%S %z')"
  "$PY" -u "${REPO_DIR}/scripts/jarvis_news_feedback_sync.py" --apply --days 3 --window 30
  rc=$?
  # 0=成功 3=ボットが #news に未参加 4=評価は記録・要約表が未適用（部分成功）
  echo "# end exit=${rc}"
} >>"$LOG" 2>&1

find "$LOG_DIR" -name 'sync_*.log' -mtime +30 -delete 2>/dev/null || true
