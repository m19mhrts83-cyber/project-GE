#!/bin/zsh
# アイテム500 空室日数と近所の募集家賃の見張り（毎週金曜 09:30。週1フォローの案づくり 10:00 の前）
# 本体: scripts/vacancy_rent_watch.py。設定・一覧・週報の下書きは OneDrive 215/C2_ルーティン作業/27_空室と相場の見張り/
# 結果は Slack に出さない。見直しの目安（config の alert）に当たった時だけ #ai-hub に1行（同じ空室で1回）。動かなかった時（終了コード≠0 か、条件に合う部屋が0件）だけ #ops に1行。
# ロボット確認・HTTP 4xx が出たサイトは本体が飛ばして記録する（回避しない）。それだけでは失敗にしない。
set -uo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
# Gmail（反響の数え方）と Playwright の両方が入っている selenium_env を使う（515 と同じ）
PY="${VACANCY_WATCH_PYTHON:-${JARVIS_PYTHON:-${HOME}/selenium_env/venv/bin/python}}"
LOG_DIR="${HOME}/Library/Logs/vacancy_rent_watch"
mkdir -p "$LOG_DIR"
LOG="${LOG_DIR}/run_$(date +%Y%m%d_%H%M%S).log"
cd "$REPO_DIR"
export PYTHONUNBUFFERED=1

echo "# start $(date '+%Y-%m-%d %H:%M:%S %z') main=$(git rev-parse --short HEAD 2>/dev/null)" >>"$LOG"
# #ai-hub の Webhook（目安に当たった時だけ使う）。値は出さない
if [[ -f "$REPO_DIR/.env.jarvis_private" ]]; then set -a; source "$REPO_DIR/.env.jarvis_private" >/dev/null 2>&1; set +a; fi
"$PY" -u scripts/vacancy_rent_watch.py --notify "$@" >>"$LOG" 2>&1
rc=$?
echo "# end exit=${rc} $(date '+%Y-%m-%d %H:%M:%S %z')" >>"$LOG"

matched="$(grep -oE 'matched=[0-9]+' "$LOG" | tail -1 | cut -d= -f2)"
if (( rc != 0 )) || [[ -z "$matched" || "$matched" == "0" ]]; then
  why="$(grep -vE '^#' "$LOG" | tail -1 | cut -c1-100)"
  # Webhook の値は出さない
  if [[ -f "$REPO_DIR/.env.jarvis_private" ]]; then set -a; source "$REPO_DIR/.env.jarvis_private" >/dev/null 2>&1; set +a; fi
  "$PY" scripts/jarvis_slack_webhook_post.py --channel ops --agent 000 --signal off --no-fb-footer --text \
    "【ops】空室と相場の見張り（金曜）が動かなかった exit=${rc} 件数=${matched:-不明} ${why} ログ: ~/Library/Logs/vacancy_rent_watch/" \
    >/dev/null 2>&1 || true
fi
exit $rc
