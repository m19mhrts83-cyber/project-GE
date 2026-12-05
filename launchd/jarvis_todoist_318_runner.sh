#!/bin/zsh
# 318 Todoist消化係 毎朝 10:30 の定時実行（launchd から呼ぶ）。
# - 朝枠の担当が 318 の時だけ動く（--trigger schedule。担当が 313 なら何もせず正常終了）
# - 既定は「読む・仕分け・内部ログ」だけ。載せる・送る・コメントは TODOIST_318_RUN_FLAGS に書いた時だけ
#   使える値: --publish --send-slack --write-comments --execute-auto（ほかの値があれば動かさない。--execute-auto は材料出しまで）
# - 停止: .jarvis_state/todoist_318/STOP を置く、または TODOIST_318_STOP=1
# - 313 統合（2026-12-05・松野さん決定）: 313 の定時2本（金曜20:00 週の整理・毎日19:30 閉じ漏れ検知）はここへ移した
#   毎朝: 313 閉じ漏れ検知（提案を Nody /313?tab=misses に置くだけ。Todoist は触らない）
#   金曜の朝だけ: 313 週の整理（A 根拠のはっきりした済みを閉じて7日戻せる＋B やめる提案を /313/bulk・#consult に1通）
#   どちらも 318 のフラグに関係なく従来どおり動く。313 分だけ止める: TODOIST_318_SKIP_313=1
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PY="${HOME}/selenium_env/venv/bin/python"
LOG_DIR="${HOME}/Library/Logs/jarvis_todoist_318"
mkdir -p "$LOG_DIR"
STAMP="$(date +%Y%m%d_%H%M%S)"
LOG="${LOG_DIR}/run_${STAMP}_$$.log"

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

EXTRA=()
for f in ${=TODOIST_318_RUN_FLAGS:-}; do
  case "$f" in
    --publish|--send-slack|--write-comments|--execute-auto) EXTRA+=("$f") ;;
    *) echo "# 想定外のフラグ（${f}）。動かさない" >>"$LOG"; exit 2 ;;
  esac
done

{
  echo "# start $(date '+%Y-%m-%d %H:%M:%S %z') flags=${EXTRA[*]:-なし}"
  set +e
  "$PY" -u "${REPO_DIR}/scripts/jarvis_todoist_318_triage.py" run --trigger schedule "${EXTRA[@]}"
  rc=$?
  set -e

  # 313 の定時分（318 の後に回す。週の整理は 318 の待ちを除くので順番が大事）
  fails313=()
  if [[ "${TODOIST_318_SKIP_313:-}" != "1" ]]; then
    export TODOIST_313_AUTHOR="${TODOIST_313_AUTHOR:-FRIDAY}"
    set +e
    echo "# 313 閉じ漏れ検知"
    "$PY" -u "${REPO_DIR}/scripts/jarvis_todoist_313_done_elsewhere.py" --publish
    leak_rc=$?
    set -e
    (( leak_rc == 0 )) || fails313+=("313閉じ漏れ exit ${leak_rc}")
    DOW="${T318_DOW_OVERRIDE:-$(TZ=Asia/Tokyo date +%u)}"  # 1=月 … 5=金
    if [[ "$DOW" == "5" ]]; then
      set +e
      echo "# 313 週の整理（金曜）"
      "$PY" -u "${REPO_DIR}/scripts/jarvis_todoist_313_weekly.py" --apply
      weekly_rc=$?
      set -e
      (( weekly_rc == 0 )) || fails313+=("313週の整理 exit ${weekly_rc}")
    fi
  else
    echo "# 313 分は TODOIST_318_SKIP_313=1 で見送り"
  fi

  if (( ${EXTRA[(Ie)--send-slack]} )); then
    parts=()
    if (( rc != 0 )); then
      # 同時起動や前回の通知を混同しないよう、このプロセスの run だけ確認。
      run_id=$(sed -nE 's/^318_run_id=(r318-[0-9]{8}T[0-9]{6}-[0-9a-f]{4})$/\1/p' "$LOG")
      if [[ -z "$run_id" ]] || ! /usr/bin/python3 -c '
import json, sys
from pathlib import Path
try:
    sent = json.loads(Path(sys.argv[1]).read_text()).get("notify", {}).get("ops_sent") is True
except (OSError, ValueError, AttributeError):
    sent = False
sys.exit(0 if sent else 1)
' ".jarvis_state/todoist_318/runs/${run_id}.json"; then
        parts+=("exit ${rc}")
      fi
    fi
    parts+=("${fails313[@]}")
    if (( ${#parts} )); then
      post_py="$PY"
      [[ -x "$post_py" ]] || post_py=/usr/bin/python3
      "$post_py" scripts/jarvis_slack_webhook_post.py \
        --channel ops --signal off --username "300 ラス隊長" --agent 318 --no-fb-footer \
        --text "【300 ラス隊長】🔴318 Todoist消化係 異常終了（${(j:・:)parts}）｜次回10:30に再試行" || echo "# ops 通知失敗"
    fi
  fi
  (( rc != 0 )) || (( ${#fails313} == 0 )) || rc=1
  echo "# end exit=${rc}"
} >>"$LOG" 2>&1
exit "$rc"
