#!/bin/zsh
# 家賃入金照合 月2回（取り込み → 月次チェック → フォロー下書き）。送信・--promote は一切しない。
# 順に実行し、途中で失敗したら後続を止めてログに残す。Slack は 600室の方針（2026-12-11）で
# 「下書きが出た」「失敗した」時だけ。正常は .jarvis_state の控えのみ。
# 停止: JARVIS_RENT_CHECK_DISABLE=1
set -euo pipefail

# ── 差し替え（環境で変わる所はここだけ。物件・取引先・金額は書かない。設定は非公開の config/rent_step_up.yaml）──
PY="${HOME}/selenium_env/venv/bin/python"        # 差し替え: Python のパス
LOG_DIR="${HOME}/Library/Logs/jarvis_rent_deposit"  # 差し替え: ログの置き場
# ──────────────────────────────────────────────────────────────────────

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$LOG_DIR"
STAMP="$(date +%Y%m%d_%H%M%S)"
LOG="${LOG_DIR}/run_${STAMP}.log"

if [[ "${JARVIS_RENT_CHECK_DISABLE:-0}" == "1" ]]; then
  echo "# disabled (JARVIS_RENT_CHECK_DISABLE=1)" >>"$LOG"
  exit 0
fi

cd "$REPO_DIR"
export PYTHONUNBUFFERED=1
if [[ -f "${REPO_DIR}/.env.jarvis_private" ]]; then
  set +e
  set -a
  # shellcheck disable=SC1091
  source "${REPO_DIR}/.env.jarvis_private" 2>>"${LOG_DIR}/env_source.err.log"
  set +a
  set -e
fi

post() { # $1=channel $2=text（件数と状態だけ。号室・金額・取引先は書かない）
  "$PY" "${REPO_DIR}/scripts/jarvis_slack_webhook_post.py" --channel "$1" --agent 118 --signal off --no-fb-footer --text "$2" >>"$LOG" 2>&1 || true
}
quiet() { # 正常の控え（Slack には出さない）
  "$PY" -c "import sys; sys.path.insert(0,'${REPO_DIR}/scripts'); import jarvis_quiet_report as q; q.record('rent_deposit_check', sys.argv[1])" "$1" >>"$LOG" 2>&1 || true
}
fail() { # $1=工程名 $2=exit code
  echo "# FAILED step=$1 exit=$2（後続は実行しない）" >>"$LOG"
  post ops "【ops】家賃入金照合が止まりました（工程: $1 / exit $2）。ログ: ${LOG}"
  exit "$2"
}

echo "# start $(date '+%Y-%m-%d %H:%M:%S %z')" >>"$LOG"
set +e
# 1) 取り込み
"$PY" -u scripts/jarvis_rent_deposit_ingest.py >>"$LOG" 2>&1
rc=$?; (( rc == 0 )) || fail "取り込み" "$rc"
# 2) 月次チェック（exit 1 = 要フォローあり。失敗ではない）
"$PY" -u scripts/jarvis_rent_step_monthly_check.py --mark-done >>"$LOG" 2>&1
rc=$?; (( rc == 0 || rc == 1 )) || fail "月次チェック" "$rc"
# 3) フォロー下書き（下書きまで。--promote は付けない）
"$PY" -u scripts/jarvis_rent_deposit_follow_drafts.py --from-state >>"$LOG" 2>&1
rc=$?; (( rc == 0 )) || fail "フォロー下書き" "$rc"
set -e

# 件数だけ取り出す
counts="$("$PY" - <<'PYEOF'
import json, os
base = os.environ.get("JARVIS_STATE_DIR") or ".jarvis_state"
d = (json.load(open(os.path.join(base, "rent_step_monthly.json"), encoding="utf-8")).get("last_result") or {}).get("follow_drafts") or {}
print(d.get("draft_count", 0), d.get("watch_count", 0))
PYEOF
)" || counts="? ?"
draft_n="${counts% *}"; watch_n="${counts#* }"
echo "# end ok drafts=${draft_n} watching=${watch_n} $(date '+%H:%M:%S')" >>"$LOG"

if [[ "$draft_n" == "?" ]]; then
  post ops "【ops】家賃入金照合: 結果の件数を読めませんでした。ログ: ${LOG}"
elif (( draft_n > 0 )); then
  post report "【家賃入金】フォロー下書きが ${draft_n} 件できました（様子見 ${watch_n} 件）。送信は未実施。内容は /rent-step で確認。"
else
  quiet "家賃入金照合 正常（下書き0件・様子見 ${watch_n} 件）"
fi
