#!/bin/zsh
# 業者開拓の日報（アイテム524）— 毎朝、S2/S9 の送った先・未送信の理由・持ち越しを PDF と本文(.txt)にするだけ。
# 投稿はここではしない（Orca のペド隊長が 8:05 に出す）。逃げ道: JARVIS_VENDOR_DAILY_REPORT_POST=1 で従来の --post。
# 読むだけ（送信・台帳書換なし）。出力: ~/.jarvis_reports/vendor_outreach_daily/（社名入りなのでリポには入れない）
# 停止: JARVIS_VENDOR_DAILY_REPORT_DISABLE=1
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"
export PATH="$HOME/bin:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
emulate -R sh -c "set -a; . '${REPO_DIR}/.env.jarvis_private'; set +a" 2>/dev/null || true
if [[ "${JARVIS_VENDOR_DAILY_REPORT_DISABLE:-}" == "1" ]]; then echo "disabled"; exit 0; fi
# 差し替え: Python の場所
PY="${JARVIS_PYTHON:-/Users/matsunomasaharu2/selenium_env/venv/bin/python}"
LOG_DIR="$HOME/Library/Logs/jarvis_vendor_outreach_daily"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/run_$(date +%Y%m%d).log"
# Mac が寝ていた朝は、起きた直後（ネット未接続）に取り逃しの回が走り DNS で落ちる（2026-12-19 08:27・314 週次）。
# 名前が引けるまで最大 3 分待ってから始める。待っても繋がらなければそのまま走らせ、失敗はログに残す。
wait_network() {
  local url="${JARVIS_SUPABASE_URL:-https://slack.com}" i
  for i in {1..18}; do
    /usr/bin/curl -s -o /dev/null --max-time 5 "$url" && return 0
    sleep "${JARVIS_NET_WAIT_STEP_SEC:-10}"
  done
  return 1
}
POST_ARGS=()
[[ "${JARVIS_VENDOR_DAILY_REPORT_POST:-}" == "1" ]] && POST_ARGS=(--post)
{
  echo "======== $(date '+%Y-%m-%d %H:%M:%S') ========"
  wait_network || echo "# network not ready after wait（そのまま実行）"
  JARVIS_VENDOR_LEDGER_BACKEND="${JARVIS_VENDOR_LEDGER_BACKEND:-supabase}" \
    "$PY" "$REPO_DIR/scripts/jarvis_vendor_outreach_daily_report.py" "${POST_ARGS[@]}"
} >>"$LOG" 2>&1
find "$LOG_DIR" -name 'run_*.log' -mtime +14 -delete 2>/dev/null || true
