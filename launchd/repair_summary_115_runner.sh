#!/bin/zsh
# 115 修繕進捗要約係の launchd ランナー（毎日10:30・AI なし）。
# 何をする: scripts/jarvis_repair_summary_115.py run を1回呼ぶ。やり取りと修繕の記録を読むだけで、
#   要約を社員の output/ に残し、Slack（#report、返信待ちがある日は #consult、読めない日は #ops）へ出す。
# 秘密: Slack の Webhook と YORITOORI_BASE_PATH などを <リポ>/.env.jarvis_private から読む。値はログに出さない。
# 設定: JARVIS_REPAIR_SUMMARY_115_DISABLE=1 で何もしない / REPAIR_SUMMARY_115_DRY_RUN=1 で Slack に出さない /
#   JARVIS_PYTHON で Python を差し替え。
# ログ: ~/Library/Logs/jarvis_repair_summary_115/run_YYYYMMDD.log（14日で消す）
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"
ENV_FILE="${JARVIS_PRIVATE_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}"
if [[ -f "$ENV_FILE" ]]; then
  emulate -R sh -c "set -a; . '${ENV_FILE}'; set +a" >/dev/null 2>&1 || true
fi
export PATH="$HOME/bin:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
PY="${JARVIS_PYTHON:-${HOME}/selenium_env/venv/bin/python}"
[[ -x "$PY" ]] || PY="$(command -v python3)"
ARGS=(run --trigger schedule)
[[ "${REPAIR_SUMMARY_115_DRY_RUN:-}" == "1" ]] && ARGS+=(--dry-run)
LOG_DIR="${HOME}/Library/Logs/jarvis_repair_summary_115"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/run_$(date +%Y%m%d).log"
rc=0
{
  echo "======== $(date '+%Y-%m-%d %H:%M:%S') ========"
  if [[ "${JARVIS_REPAIR_SUMMARY_115_DISABLE:-0}" == "1" ]]; then
    echo "115: disabled（ランナーで止めた）"
  else
    "$PY" -u "${REPO_DIR}/scripts/jarvis_repair_summary_115.py" "${ARGS[@]}" || rc=$?
  fi
} >>"$LOG" 2>&1
find "$LOG_DIR" -name 'run_*.log' -mtime +14 -delete 2>/dev/null || true
exit "$rc"
