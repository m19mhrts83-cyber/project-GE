#!/bin/zsh
# Zaim 銀行連携ウォッチ（火・金）→ Zaim Watch runner（安全自動適用＋費目見直し通知＋watch push）
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LOG_DIR="${HOME}/Library/Logs/jarvis_zaim"
mkdir -p "$LOG_DIR"
PY="${HOME}/selenium_env/venv/bin/python"
STATE_DIR="${REPO_DIR}/.jarvis_state"
ENV_FILE="${REPO_DIR}/.env.jarvis_private"
LOCK_DIR="${LOG_DIR}/zaim_bank_sync_friday.lock"

ts="$(date '+%Y-%m-%dT%H:%M:%S%z')"
echo "[$ts] zaim_bank_sync_friday start" >>"${LOG_DIR}/bank_sync.out.log"

if [[ -f "$ENV_FILE" ]]; then
  set +eu
  # emulate -R sh は allexport を無効化するため、set -a は emulate の内側で行う
  # （外側だと変数が子プロセスへ export されず ZAIM_PASSWORD 未設定で落ちていた）
  emulate -R sh -c "set -a; . '${ENV_FILE}'; set +a" 2>>"${LOG_DIR}/env_source.err.log" || true
  set -euo pipefail
fi

if [[ "${JARVIS_ZAIM_BANK_SYNC_DISABLE:-}" == "1" ]]; then
  echo "[$ts] disabled via JARVIS_ZAIM_BANK_SYNC_DISABLE" >>"${LOG_DIR}/bank_sync.out.log"
  exit 0
fi

cd "$REPO_DIR"

# ふた閉じの短い起床（DarkWake）では、ネットが無いか、つながっても十数秒でまた眠る。
# ふつうに起きていて（画面が使える状態）ネットがつながるまで、この回の中で待つ。眠っている間は
# このプロセスも止まり、起きたら続きから確かめる。日をまたぐか上限（既定 12時間）を過ぎたら何もせず終わる。
source "${REPO_DIR}/launchd/lib_wait_network.sh"
PMSET="${JARVIS_PMSET_BIN:-/usr/bin/pmset}"
in_dark_wake() {
  local caps
  caps="$("$PMSET" -g systemstate 2>/dev/null)" || return 1
  [[ "$caps" == *Capabilities* && "$caps" != *Graphics* ]]
}
start_day="$(date '+%Y-%m-%d')"
deadline=$(( $(date +%s) + ${JARVIS_ZAIM_BANK_WAIT_MAX_SEC:-43200} ))
waiting=0
while in_dark_wake || ! jarvis_wait_network "${JARVIS_ZAIM_NET_CHECK_URL:-https://zaim.net}" 1; do
  if [[ "$(date '+%Y-%m-%d')" != "$start_day" ]] || (( $(date +%s) >= deadline )); then
    echo "[$(date '+%Y-%m-%dT%H:%M:%S%z')] zaim_bank_sync_friday ネット未接続で見送り（待っても始められなかった。次の火・金の回に任せる）" \
      >>"${LOG_DIR}/bank_sync.out.log"
    exit 0
  fi
  if (( ! waiting )); then
    echo "[$(date '+%Y-%m-%dT%H:%M:%S%z')] zaim_bank_sync_friday ネット未接続か短い起床なので待つ" >>"${LOG_DIR}/bank_sync.out.log"
    waiting=1
  fi
  sleep "${JARVIS_NET_WAIT_STEP_SEC:-30}"
done
if (( waiting )); then
  echo "[$(date '+%Y-%m-%dT%H:%M:%S%z')] zaim_bank_sync_friday 待ち終わり。始める" >>"${LOG_DIR}/bank_sync.out.log"
fi

# ロックは待ちの後で取る（待っている間に再起動しても、ロックが残らない）
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  echo "[$ts] skip: already running" >>"${LOG_DIR}/bank_sync.out.log"
  exit 0
fi
trap 'rmdir "$LOCK_DIR" 2>/dev/null || true' EXIT INT TERM

# Zaim 連携設定ページの「最終更新」・エラー表示を読む（読み取り専用・押す操作なし）。
# 同じ 9:00 に手動口座の更新（Orca の定時）が共有ロックを数分持つことがあるので、待ちは 10 分まで。
# 取れなければ前回分を残し、check は従来の CSV 判定に戻る。週2回（火・金）だけ。
"$PY" scripts/jarvis_zaim_online_accounts.py --fetch --headless --lock-wait 600 \
  >>"${LOG_DIR}/bank_sync.out.log" 2>>"${LOG_DIR}/bank_sync.err.log" || true
"$PY" scripts/jarvis_zaim_bank_sync_check.py --force-prompt --mark-prompted \
  >>"${LOG_DIR}/bank_sync.out.log" 2>>"${LOG_DIR}/bank_sync.err.log" || true

# Zaim Watch: 品質検知 → 安全な集計設定の自動適用 → changelog → watch push
# （finance は火・金 CSV 12:00 が本線。09:00 は二重取込直し＋費目見直し通知）
"$PY" scripts/jarvis_zaim_watch_runner.py --skip-finance \
  >>"${LOG_DIR}/bank_sync.out.log" 2>>"${LOG_DIR}/bank_sync.err.log" || true

# /zaim「今すぐ更新」キューがあれば check まで実行
"$PY" scripts/jarvis_zaim_refresh_queue_poll.py --apply \
  >>"${LOG_DIR}/bank_sync.out.log" 2>>"${LOG_DIR}/bank_sync.err.log" || true

# stale のみ連携更新（OTP が出たら --try-otp で1回試す。失敗で止める。無限リトライしない）
# Playwright は CSV 週次と zaim_playwright.lock 共有（--lock-wait）
if [[ "${JARVIS_ZAIM_BANK_AUTO_UPDATE:-1}" != "0" ]]; then
  OTP_FLAG=()
  if [[ "${JARVIS_ZAIM_BANK_TRY_OTP:-1}" != "0" ]]; then
    OTP_FLAG=(--try-otp)
  fi
  "$PY" scripts/jarvis_zaim_bank_sync_manual.py --from-stale --headless --lock-wait 600 \
    "${OTP_FLAG[@]}" \
    >>"${LOG_DIR}/bank_sync.out.log" 2>>"${LOG_DIR}/bank_sync.err.log" || true
  "$PY" scripts/jarvis_zaim_bank_sync_check.py \
    >>"${LOG_DIR}/bank_sync.out.log" 2>>"${LOG_DIR}/bank_sync.err.log" || true
  # 残留 stale / OTP 系は Todoist（dedupe あり）
  "$PY" scripts/jarvis_zaim_bank_notify.py \
    >>"${LOG_DIR}/bank_sync.out.log" 2>>"${LOG_DIR}/bank_sync.err.log" || true
fi

echo "[$(date '+%Y-%m-%dT%H:%M:%S%z')] zaim_bank_sync_friday done" >>"${LOG_DIR}/bank_sync.out.log"
