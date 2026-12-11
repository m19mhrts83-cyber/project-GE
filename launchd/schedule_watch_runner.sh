#!/bin/zsh
# 定時の見張り（アイテム419）— 全室の定時を外から集めて判定する（30分ごと・AI なし・Slack に出さない）。
# 結果: .jarvis_state/schedule_watch.json（315 の「異常→1手」が読む）と Supabase schedule_heartbeats（/schedule-watch）
# 停止: JARVIS_SCHEDULE_WATCH_DISABLE=1
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"
# gh・orca は launchd の PATH に入らない
export PATH="$HOME/bin:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
emulate -R sh -c "set -a; . '${REPO_DIR}/.env.jarvis_private'; set +a" 2>/dev/null || true
# 差し替え: Python の場所
PY="${JARVIS_PYTHON:-/Users/matsunomasaharu2/selenium_env/venv/bin/python}"
LOG_DIR="$HOME/Library/Logs/jarvis_schedule_watch"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/run_$(date +%Y%m%d).log"
{
  echo "======== $(date '+%Y-%m-%d %H:%M:%S') ========"
  "$PY" "$REPO_DIR/scripts/jarvis_schedule_watch.py" run --apply --quiet
} >>"$LOG" 2>&1
# ログは14日分だけ残す
find "$LOG_DIR" -name 'run_*.log' -mtime +14 -delete 2>/dev/null || true
