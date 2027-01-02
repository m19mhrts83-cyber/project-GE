#!/bin/zsh
# Jarvis: Zaim CSV 毎日 12:00（2026-12-06 松野さん決定）エクスポート → finance / energy metrics push
# （Mac 朝オープン時の取りこぼしフォールバックからも呼ばれる）
# ログ: ~/Library/Logs/jarvis_zaim/
#
# 教訓（2026-09）:
# - source .env 前に set -u だと $ を含むパスワードで落ちる
# - OneDrive CSV 直後の読取は Resource deadlock になりやすい → ローカルコピー＋再試行
# - export 成功後の push 失敗で last_ok=false にしない（失敗理由を分類して state に残す）
# 教訓（2026-11）: launchd の PATH に /usr/local/bin は無い → MQ 月次の npx が見つからず停止
# 教訓（2027-01・アイテム880）: 年明けは「今年 1/1〜今日」の明細が 0 件で、Zaim はダウンロードを始めず
#   「データがありません」を返す。180 秒待って TimeoutError → network_transient と誤分類され 3 回連続失敗していた。
#   → export が終了コード 3（0件・正常）を返す。失敗（download_not_started など）とは分ける。
#   → 1 月は前年分（前年 1/1〜12/31）も毎回取り直す（12 月の明細が後から入るため）。止める: ZAIM_CSV_PREV_YEAR=0
set -euo pipefail
export PATH="/usr/local/bin:/opt/homebrew/bin:${PATH:-/usr/bin:/bin:/usr/sbin:/sbin}"
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
ZAIM_DIR="${REPO_DIR}/215_kamiooya/C1_cursor/finance/zaim_budget_sync"
PY="${HOME}/selenium_env/venv/bin/python"
LOG_DIR="${HOME}/Library/Logs/jarvis_zaim"
STATE_DIR="${REPO_DIR}/.jarvis_state"
STATE_JSON="${STATE_DIR}/zaim_csv_weekly.json"
LOCAL_CSV_DIR="${ZAIM_DIR}/downloads"
mkdir -p "$LOG_DIR" "$STATE_DIR" "$LOCAL_CSV_DIR"
LOCK_DIR="${LOG_DIR}/zaim_csv_weekly.lock"
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  echo "# skip $(date +%Y-%m-%dT%H:%M:%S%z): already running" >>"${LOG_DIR}/weekly_skip.log"
  exit 0
fi
PW_HELD=0
trap '[[ "$PW_HELD" -eq 1 ]] && rm -rf "$PW_LOCK" 2>/dev/null; rmdir "$LOCK_DIR" 2>/dev/null || true' EXIT INT TERM

# CSV を取る前に、許可リスト（config の question_auto。今は PayPayカードだけ）の連携更新を 1 日 1 回だけ押す。
# 「追加の質問」が出た時だけ iMessage の確認コードを入れる（値はログに出ない）。その日に押し済みなら画面も開かない。
# 同じ回に、先回りの更新（--keepalive・アイテム822 段2）も動く: 名簿の keepalive_days がある API 銀行のうち、最終更新が
# 3日以上前の口座だけを、1口座1日1回・22〜7時なし・1回6件までで押す。**YAML の keepalive.enabled が true の時だけ**
# 押す（既定は false。大佐の了承まで有効にしない）。止める: JARVIS_ZAIM_KEEPALIVE_DISABLE=1／keepalive.enabled: false
# 失敗しても CSV 取込みは続ける。止める: JARVIS_ZAIM_QUESTION_DISABLE=1
(
  set +eu
  set -a
  source "${REPO_DIR}/.env.jarvis_private" 2>/dev/null
  set +a
  cd "$REPO_DIR" || exit 0
  echo "# start $(date +%Y-%m-%dT%H:%M:%S%z)"
  "$PY" scripts/jarvis_zaim_bank_sync_manual.py --question-only --keepalive --headless --lock-wait 120 --wait-sec 420
  echo "# question_update rc=$?"
) >>"${LOG_DIR}/question_update.log" 2>&1 || true

# 連携設定ページの写しが今日の物でなければ、1回だけ読み直す（アイテム825・読むだけ。押す操作なし）。
# KPI の「口座×日」の記録は、その日の写しが無い日を「確かめられなかった」にする。火・金 09:00 と上の question-only で
# 今日の写しが取れていれば、画面は開かない。失敗しても CSV 取込みは続ける。止める: JARVIS_ZAIM_SNAPSHOT_DAILY_DISABLE=1
(
  set +eu
  set -a
  source "${REPO_DIR}/.env.jarvis_private" 2>/dev/null
  set +a
  cd "$REPO_DIR" || exit 0
  if [[ "${JARVIS_ZAIM_SNAPSHOT_DAILY_DISABLE:-0}" == "1" ]]; then
    echo "# snapshot_daily disabled"
  elif "$PY" scripts/jarvis_zaim_link_kpi.py --snapshot-today; then
    echo "# snapshot_daily: 今日の写しあり。画面は開かない"
  else
    echo "# start $(date +%Y-%m-%dT%H:%M:%S%z)"
    "$PY" scripts/jarvis_zaim_online_accounts.py --fetch --headless --lock-wait 120
    echo "# snapshot_daily rc=$?"
  fi
) >>"${LOG_DIR}/snapshot_daily.log" 2>&1 || true

# 同意の台帳を更新する（アイテム822 段3・読むだけ。銀行サイトも Zaim の更新ボタンも触らない）。
# 上の写しから「切れ・復旧・延長型の最後の更新」を台帳に写し、止まった口座はすぐ #ai-hub へ（夜は出さない）。
# 手動の銀行で期限が14日以内になった口座は Todoist に1件だけ起票する（重複起票・閉じるはしない）。
# 台帳の初期値は非公開の seed（.jarvis_state/zaim_consent_seed.private.json）から1回だけ。失敗しても CSV 取込みは続ける。
# 止める: JARVIS_ZAIM_CONSENT_DISABLE=1
(
  set +eu
  set -a
  source "${REPO_DIR}/.env.jarvis_private" 2>/dev/null
  set +a
  cd "$REPO_DIR" || exit 0
  if [[ "${JARVIS_ZAIM_CONSENT_DISABLE:-0}" == "1" ]]; then
    echo "# consent_ledger disabled"
  else
    echo "# start $(date +%Y-%m-%dT%H:%M:%S%z)"
    "$PY" scripts/jarvis_zaim_consent_ledger.py --update --seed --notify
    echo "# consent_ledger rc=$?"
  fi
) >>"${LOG_DIR}/consent_ledger.log" 2>&1 || true

# 銀行更新（bank_sync_manual）と共有 — 同時 Playwright でセッション破壊しない
PW_LOCK="${LOG_DIR}/zaim_playwright.lock"
PW_WAIT_UNTIL=$(( $(date +%s) + 180 ))
while ! mkdir "$PW_LOCK" 2>/dev/null; do
  if [[ $(date +%s) -ge $PW_WAIT_UNTIL ]]; then
    echo "# skip $(date +%Y-%m-%dT%H:%M:%S%z): playwright lock busy (bank update)" >>"${LOG_DIR}/weekly_skip.log"
    rmdir "$LOCK_DIR" 2>/dev/null || true
    exit 0
  fi
  sleep 3
done
echo "csv_weekly pid=$$ at=$(date +%Y-%m-%dT%H:%M:%S%z)" >"${PW_LOCK}/owner.txt"
PW_HELD=1
STAMP="$(date +%Y%m%d_%H%M%S)"
LOG="${LOG_DIR}/weekly_${STAMP}.log"
YEAR="$(date +%Y)"
END_DATE="$(date +%Y-%m-%d)"
NOW_ISO="$(date +%Y-%m-%dT%H:%M:%S%z)"

cd "$REPO_DIR"
# nounset を一時解除してから env を読む（$ を含む値対策）
if [[ -f "${REPO_DIR}/.env.jarvis_private" ]]; then
  set +u
  set -a
  # shellcheck disable=SC1091
  source "${REPO_DIR}/.env.jarvis_private" 2>/dev/null || true
  set +a
  set -u
fi

write_state() {
  local ok="$1"
  local msg="$2"
  local csv_path="$3"
  local err_kind="${4:-}"
  "$PY" - "$STATE_JSON" "$ok" "$msg" "$csv_path" "$NOW_ISO" "$YEAR" "$END_DATE" "$err_kind" <<'PY'
import json, sys
from pathlib import Path
path, ok, msg, csv_path, now, year, end, err_kind = sys.argv[1:9]
prev = {}
p = Path(path)
if p.is_file():
    try:
        prev = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        prev = {}
data = {
    **prev,
    "updated_at": now,
    "year": int(year),
    "end_date": end,
    "last_ok": ok == "1",
    "last_message": msg[:500],
    "csv_path": csv_path or prev.get("csv_path"),
}
if err_kind:
    data["last_error_kind"] = err_kind
if ok == "1":
    data["last_success_at"] = now
    data["last_error"] = None
    data["last_error_kind"] = None
else:
    data["last_error"] = msg[:500]
    data["last_error_at"] = now
p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
}

classify_export_error() {
  local log_snip
  log_snip="$(tail -n 40 "$LOG" 2>/dev/null || true)"
  if print -r -- "$log_snip" | grep -q 'ZAIM_DOWNLOAD_NOT_STARTED'; then
    # ダウンロードが始まらず、0件の画面も出なかった。ネットワークの一時障害ではない
    print -r -- "download_not_started"
  elif print -r -- "$log_snip" | grep -qiE 'session_missing|STORAGE_STATE|先に.*login|ログイン完了を待ちましたが'; then
    print -r -- "session_expired"
  elif print -r -- "$log_snip" | grep -qiE 'ERR_NETWORK_CHANGED|net::ERR_|TimeoutError|Timeout [0-9]+ms'; then
    print -r -- "network_transient"
  elif print -r -- "$log_snip" | grep -qiE 'Resource deadlock|Errno 11'; then
    print -r -- "onedrive_deadlock"
  else
    print -r -- "export_failed"
  fi
}

CSV_OUT="${HOME}/Library/CloudStorage/OneDrive-個人用/215_神・大家さん倶楽部/50_税金,確定申告/${YEAR}年度/Zaim.${YEAR}年度.csv"
LOCAL_CSV="${LOCAL_CSV_DIR}/Zaim.${YEAR}年度.local_copy.csv"

{
  echo "# start ${NOW_ISO}"
  echo "# year=${YEAR} end_date=${END_DATE}"

  if [[ ! -f "${ZAIM_DIR}/.zaim_storage_state.json" ]]; then
    echo "# ERROR: Zaim セッションなし。.zaim_storage_state.json がありません。"
    echo "# 再ログイン: cd ${ZAIM_DIR} && ${PY} zaim_budget_apply.py --login --login-method email"
    write_state "0" "session_missing: run zaim_budget_apply.py --login" "" "session_expired"
    exit 1
  fi

  set +e
  "$PY" "${ZAIM_DIR}/zaim_csv_export.py" \
    --year "$YEAR" \
    --end-date "$END_DATE" \
    --headless \
    --login-method email \
    --retries 2
  EXP_RC=$?
  set -e

  # 終了コード 3 = 指定期間（今年 1/1〜今日）が 0 件で、Zaim が「データがありません」を返した。失敗ではない。
  EMPTY_YEAR=0
  if [[ "$EXP_RC" -eq 3 ]]; then
    EMPTY_YEAR=1
    EXP_RC=0
    echo "# export empty: ${YEAR} 年は 1/1〜${END_DATE} の明細が 0 件（正常）。CSV は作らず、後続の取込み・見張りは続ける"
  fi

  if [[ "$EXP_RC" -ne 0 ]]; then
    KIND="$(classify_export_error)"
    echo "# ERROR: zaim_csv_export failed rc=${EXP_RC} kind=${KIND}"
    case "$KIND" in
      session_expired)
        echo "# セッション切れの可能性。再ログイン:"
        echo "#   cd ${ZAIM_DIR} && ${PY} zaim_budget_apply.py --login --login-method email"
        write_state "0" "export_failed rc=${EXP_RC} kind=session_expired（要ログイン）" "" "$KIND"
        ;;
      download_not_started)
        echo "# ダウンロードが始まらず「データがありません」も出なかった（0件ではない）。画面の変化・ブロックを確認"
        write_state "0" "export_failed rc=${EXP_RC} kind=download_not_started（0件以外）" "" "$KIND"
        ;;
      network_transient)
        echo "# ネットワーク一時障害。数分後に再実行可（再ログイン不要のことが多い）"
        write_state "0" "export_failed rc=${EXP_RC} kind=network_transient（ERR_NETWORK / timeout）" "" "$KIND"
        ;;
      *)
        write_state "0" "export_failed rc=${EXP_RC} kind=${KIND}" "" "$KIND"
        ;;
    esac
    exit "$EXP_RC"
  fi

  # 前年分（前年 1/1〜12/31）: 1 月のうちは毎回取り直す（12 月の明細が後から入るため）。
  # 今年分の結果（成功・0件）とは独立。失敗しても今年分の取込みは続け、最後に state の文言へ残す。
  # ZAIM_CSV_PREV_YEAR: auto（既定・1 月だけ）/ 1（常に）/ 0（しない）
  PREV_YEAR=$((YEAR - 1))
  PREV_REFRESHED=0
  PREV_FAIL_KIND=""
  PREV_MODE="${ZAIM_CSV_PREV_YEAR:-auto}"
  if [[ "$PREV_MODE" == "1" || ( "$PREV_MODE" == "auto" && "$(date +%m)" == "01" ) ]]; then
    echo "# prev-year export: ${PREV_YEAR} 年 1/1〜12/31"
    set +e
    "$PY" "${ZAIM_DIR}/zaim_csv_export.py" \
      --year "$PREV_YEAR" \
      --headless \
      --login-method email \
      --retries 2
    PREV_RC=$?
    set -e
    if [[ "$PREV_RC" -eq 0 || "$PREV_RC" -eq 3 ]]; then
      PREV_REFRESHED=1
      echo "# prev-year export ok (${PREV_YEAR})"
    else
      PREV_FAIL_KIND="$(classify_export_error)"
      echo "# WARN: prev-year export failed rc=${PREV_RC} kind=${PREV_FAIL_KIND}（今年分の取込みは続ける）"
    fi
  else
    echo "# skip prev-year export (1 月のみ。今月=$(date +%m))"
  fi

  if [[ "$EMPTY_YEAR" -eq 0 ]]; then
    if [[ ! -f "$CSV_OUT" ]]; then
      echo "# ERROR: CSV が見つかりません: ${CSV_OUT}"
      write_state "0" "csv_missing after export" "" "csv_missing"
      exit 1
    fi
    echo "# export ok → ${CSV_OUT}"
  else
    echo "# export ok（${YEAR} 年は 0 件・CSV なし）"
  fi
  # OneDrive 直読の deadlock 回避: ローカルへコピーしてから metrics
  METRICS_CSV="$CSV_OUT"
  if [[ "$EMPTY_YEAR" -eq 0 ]]; then
    set +e
    cp -f "$CSV_OUT" "$LOCAL_CSV"
    CP_RC=$?
    set -e
    if [[ "$CP_RC" -eq 0 && -f "$LOCAL_CSV" ]]; then
      METRICS_CSV="$LOCAL_CSV"
      echo "# local copy for metrics → ${LOCAL_CSV}"
      export ZAIM_CSV_OVERRIDE="$LOCAL_CSV"
    fi
  fi

  PUSH_OK=1
  FM_RC=1
  EN_RC=1
  set +e
  if [[ "$EMPTY_YEAR" -eq 1 ]]; then
    # 0 件の年は集計する行がない（CSV もない）。後続（KPI 書込み・見張り等）は止めない
    FM_RC=0
    echo "# skip finance_metrics ${YEAR} (0 件)"
  else
    for attempt in 1 2 3; do
      "$PY" "${REPO_DIR}/scripts/jarvis_finance_metrics.py" --year "$YEAR" --csv "$METRICS_CSV" --push
      FM_RC=$?
      if [[ "$FM_RC" -eq 0 ]]; then
        break
      fi
      echo "# finance_metrics retry ${attempt} rc=${FM_RC}"
      sleep 3
    done
  fi
  if [[ "$FM_RC" -ne 0 ]]; then
    PUSH_OK=0
    echo "# WARN: finance_metrics failed after retries rc=${FM_RC}"
  fi
  # 毎日: CSV 取込み・今年の metrics・energy・Watch・重複外し・見張り類・残高系（2026-12-06 松野さん）。
  # 金曜だけ: 前年 metrics・MQ 月次 refresh・エアウォレット確認（土日に見るため。火曜は外す）。
  # 手動で全部回すなら ZAIM_CSV_HEAVY=1。
  DOW="$(date +%u)"  # 1=月 … 5=金
  HEAVY=0
  if [[ "${ZAIM_CSV_HEAVY:-0}" == "1" || "$DOW" == "5" ]]; then HEAVY=1; fi
  if [[ "$HEAVY" -eq 1 || "$PREV_REFRESHED" -eq 1 ]]; then
    # 前年分: 金曜、または前年 CSV を取り直した日（1 月）
    "$PY" "${REPO_DIR}/scripts/jarvis_finance_metrics.py" --year "$PREV_YEAR" --push
  else
    echo "# skip prev-year finance_metrics (金曜か 1 月のみ。今日 dow=${DOW})"
  fi
  for attempt in 1 2 3; do
    "$PY" "${REPO_DIR}/scripts/jarvis_energy_cf_collect.py" --push
    EN_RC=$?
    if [[ "$EN_RC" -eq 0 ]]; then
      break
    fi
    echo "# energy_cf retry ${attempt} rc=${EN_RC}"
    sleep 2
  done
  if [[ "$EN_RC" -ne 0 ]]; then
    PUSH_OK=0
  fi
  "$PY" "${REPO_DIR}/scripts/jarvis_zaim_watch_runner.py" --skip-finance
  # 銀行鮮度（更新ボタンは押さない）
  "$PY" "${REPO_DIR}/scripts/jarvis_zaim_bank_sync_check.py" || true
  # KPI タブ（アイテム366）: 名簿と連携設定ページの突き合わせ・正常口座の割合を毎日写す（読むだけ）
  "$PY" "${REPO_DIR}/scripts/jarvis_zaim_link_kpi.py" --push || true
  if [[ "$HEAVY" -eq 1 ]]; then
    "$PY" "${REPO_DIR}/scripts/jarvis_mq_monthly_refresh.py"
  else
    echo "# skip mq_monthly_refresh (金曜のみ)"
  fi
  if [[ "$HEAVY" -eq 1 ]]; then
    "$PY" "${REPO_DIR}/scripts/jarvis_airwallet_banks_weekly.py"
  else
    echo "# skip airwallet_banks_weekly (金曜のみ)"
  fi
  "$PY" "${REPO_DIR}/scripts/jarvis_situation_watch.py" --write
  "$PY" "${REPO_DIR}/scripts/jarvis_dashboard_push.py" --watch-only
  "$PY" "${REPO_DIR}/scripts/jarvis_zaim_refresh_queue_poll.py" --ack-only || true
  set -e

  STATE_CSV="$CSV_OUT"
  STATE_NOTE=""
  if [[ "$EMPTY_YEAR" -eq 1 ]]; then
    STATE_CSV=""
    STATE_NOTE=" · ${YEAR}年は0件（正常）"
  fi
  if [[ -n "$PREV_FAIL_KIND" ]]; then
    STATE_NOTE="${STATE_NOTE} · 前年分CSVの取得に失敗 kind=${PREV_FAIL_KIND}"
  fi
  if [[ "$PUSH_OK" -eq 1 ]]; then
    write_state "1" "export+push ok${STATE_NOTE}" "$STATE_CSV" ""
  else
    # export 自体は成功。push 一部失敗でも last_ok=true（CSV 正本は新しい）
    write_state "1" "export ok · push partial fail（ログ参照・再実行可）${STATE_NOTE}" "$STATE_CSV" "push_partial"
  fi
  # Zaim 重複外し（型Aのみ・1回5件まで）。2026-12-06 松野さん決定で CSV 取込みと同じ毎日。
  # CSV 取込み成功後だけ。失敗しても取込み全体は失敗にしない。型Bは候補数だけ出す。
  # dup_exclude 自身が Playwright 共有ロックを取るため、runner 側のロックを先に手放す。
  rm -rf "$PW_LOCK" 2>/dev/null || true
  PW_HELD=0
  echo "# --- zaim dup exclude (type A only, max 5) ---"
  set +e
  "$PY" "${REPO_DIR}/scripts/jarvis_zaim_dup_exclude.py" --apply --yes --types A --max 5
  DUP_RC=$?
  set -e
  echo "# zaim dup exclude rc=${DUP_RC}（0以外でも取込みは成功扱い。上の DUP_SUMMARY 行を参照）"
  echo "# end ok $(date '+%Y-%m-%d %H:%M:%S %z') push_ok=${PUSH_OK}"
} >>"$LOG" 2>&1
