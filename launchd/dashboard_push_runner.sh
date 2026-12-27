#!/bin/zsh
# Jarvis Dashboard → Supabase 日次 push（lanes/finance 含む）
# 先頭でカード引落ウォッチを更新し、situation_watch 経由でピンに載せる
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PY="${HOME}/selenium_env/venv/bin/python"
LOG_DIR="${HOME}/Library/Logs/jarvis_dashboard"
mkdir -p "$LOG_DIR"
STAMP="$(date +%Y%m%d_%H%M%S)"
LOG="${LOG_DIR}/push_${STAMP}.log"

cd "$REPO_DIR"
if [[ -f "${REPO_DIR}/.env.jarvis_private" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${REPO_DIR}/.env.jarvis_private"
  set +a
fi

# どの工程が固まっても、点検と「# end」まで進むための時間上限（秒を超えたら子ごと止めて 124 を返す・814 2026-12-27）
limited() {
  local sec=$1 rc=0
  shift
  /usr/bin/timeout -k 30 "$sec" "$@" || rc=$?
  if (( rc == 124 || rc == 137 )); then
    echo "# time limit ${sec}s: ${${@[2]:-$1}:t} を止めた $(date '+%H:%M:%S')" >&2
  fi
  return $rc
}

{
  echo "# start $(date '+%Y-%m-%d %H:%M:%S %z')"
  # P0: カード引落収集（金額未確定なら Vpass も試す。失敗しても push は続ける）
  limited 900 "$PY" "${REPO_DIR}/scripts/jarvis_card_debit_watch.py" --fetch-vpass-if-pending || echo "# card_debit_watch exit=$? (continue)"
  # WeStudy 取込 CI の連続成功は --mark-checked でしか進まず、人が回さないと state が古いまま「失敗」と出続けた（314 2026-11-28）。ここで毎回進める（同じ run は重複カウントしない）
  limited 300 "$PY" "${REPO_DIR}/scripts/jarvis_westudy_weekly_check.py" --mark-checked >/dev/null || echo "# westudy_weekly_check exit=$? (continue)"
  limited 600 "$PY" "${REPO_DIR}/scripts/jarvis_situation_watch.py" || echo "# situation_watch exit=$? (continue)"
  # push が落ちても下の点検（と #ops）まで進む。終了コードは点検に渡し、runner の最後で返す（814 Q3=A 2026-12-26）
  push_rc=0
  limited "${DASH_PUSH_LIMIT_SEC:-2400}" "$PY" "${REPO_DIR}/scripts/jarvis_dashboard_push.py" || push_rc=$?
  if (( push_rc == 0 )); then
    # 611: AI 使用量のいまの値を /ai-usage へ写す（失敗しても push 本体は成功扱い）
    limited 300 "$PY" "${REPO_DIR}/scripts/jarvis_ai_usage_snapshot.py" --push >/dev/null || echo "# ai_usage_snapshot exit=$? (continue)"
  else
    echo "# dashboard_push exit=${push_rc} (点検へ進む)"
  fi
  # アイテム649: AI のトークン消費（直近8日を日ごとに入れ直す・数とメタ情報だけ）。KPI ボード 9枚目。push の成否に関係なく動かし、失敗しても runner は止めない
  PATH="/Applications/Orca.app/Contents/Resources/bin:${PATH}" limited 900 "$PY" "${REPO_DIR}/scripts/jarvis_ai_token_kpi.py" --push >/dev/null || echo "# ai_token_kpi exit=$? (continue)"
  # Phase L: 814 と 815 の点検は別々（814 Q6=A 2026-12-26）。問題時だけ #ops（失敗しても push 本体は成功扱い）
  if [[ "${JARVIS_UI_CYCLE_DISABLE:-}" != "1" ]]; then
    limited 600 "$PY" "${REPO_DIR}/scripts/jarvis_ui_cycle_814.py" --post --push-rc "$push_rc" --current-log "$LOG" || echo "# ui_cycle_814 exit=$? (continue)"
    limited 600 "$PY" "${REPO_DIR}/scripts/jarvis_ui_cycle_814_815.py" --agent 815 --post --push-rc "$push_rc" || echo "# ui_cycle_815 exit=$? (continue)"
  fi
  echo "# end exit=${push_rc}"
} >>"$LOG" 2>&1
exit "$push_rc"
