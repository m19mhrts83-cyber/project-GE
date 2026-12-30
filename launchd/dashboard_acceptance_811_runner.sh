#!/bin/zsh
# 811 ダッシュボード受け入れ係の launchd ランナー（毎日17:45・AI なし）。
# 何をする: scripts/jarvis_dashboard_acceptance_811.py run を1回呼ぶ。git fetch と GitHub の配備を読み、
#   結果を ~/git-repos/.jarvis_state/811/ に残すだけ。Slack・起票・送信はしない（秘密の env は読まない）。
# 設定: JARVIS_DASHBOARD_811_DISABLE=1 で何もしない / JARVIS_PYTHON で Python を差し替え。
# ログ: ~/Library/Logs/jarvis_dashboard_acceptance_811/run_YYYYMMDD.log（14日で消す）
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"
export PATH="$HOME/bin:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
PY="${JARVIS_PYTHON:-${HOME}/selenium_env/venv/bin/python}"
[[ -x "$PY" ]] || PY="$(command -v python3)"
LOG_DIR="${HOME}/Library/Logs/jarvis_dashboard_acceptance_811"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/run_$(date +%Y%m%d).log"
rc=0
{
  echo "======== $(date '+%Y-%m-%d %H:%M:%S') ========"
  "$PY" -u "${REPO_DIR}/scripts/jarvis_dashboard_acceptance_811.py" run --trigger "定時（launchd）" || rc=$?
} >>"$LOG" 2>&1
find "$LOG_DIR" -name 'run_*.log' -mtime +14 -delete 2>/dev/null || true
exit "$rc"
