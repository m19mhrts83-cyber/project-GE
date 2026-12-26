#!/bin/zsh
# 513 需給・ペルソナ材料係の launchd ランナー（平日8:30・AI なし）。
# 何をする: scripts/jarvis_demand_persona_trial_513.py run を1回呼ぶ。需給ノートと案件の台帳を読むだけで、
#   前回より欠け・未反映が増えた日だけ Slack #report、読めない日は #ops へ出す。
# 取込: 需給ノートの取込と台帳への反映は launchd/bucho_inbox_poll_runner.sh（15分ごと）の仕事。ここではしない。
# 秘密: Supabase の鍵と Slack の Webhook を <リポ>/.env.jarvis_private から読む。値はログに出さない。
# 設定: JARVIS_DEMAND_PERSONA_513_DISABLE=1 で何もしない / DEMAND_PERSONA_513_DRY_RUN=1 で送らない /
#   JARVIS_PYTHON で Python を差し替え。
# ログ: ~/Library/Logs/jarvis_demand_persona_513/run_YYYYMMDD.log（14日で消す）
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
[[ "${DEMAND_PERSONA_513_DRY_RUN:-}" == "1" ]] && ARGS+=(--dry-run)
LOG_DIR="${HOME}/Library/Logs/jarvis_demand_persona_513"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/run_$(date +%Y%m%d).log"
rc=0
{
  echo "======== $(date '+%Y-%m-%d %H:%M:%S') ========"
  if [[ "${JARVIS_DEMAND_PERSONA_513_DISABLE:-0}" == "1" ]]; then
    echo "513: disabled（ランナーで止めた）"
  else
    "$PY" -u "${REPO_DIR}/scripts/jarvis_demand_persona_trial_513.py" "${ARGS[@]}" || rc=$?
  fi
} >>"$LOG" 2>&1
find "$LOG_DIR" -name 'run_*.log' -mtime +14 -delete 2>/dev/null || true
exit "$rc"
