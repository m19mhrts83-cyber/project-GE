#!/bin/zsh
# main checkout を origin/main に追従（ff のみ・30分ごと）。ff できないときだけ #ops へ1日1回
# 前後で非公開リポ（project-GE-private）と private_paths のファイルを行き来させる（2026-11-14）
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LOG_DIR="${HOME}/Library/Logs/jarvis_main_checkout_sync"
mkdir -p "$LOG_DIR"
export PATH="${HOME}/bin:/opt/homebrew/bin:/usr/local/bin:${PATH}"
cd "$REPO_DIR"
set -a
# shellcheck disable=SC1091
source "${REPO_DIR}/.env.jarvis_private"
set +a
PY="${HOME}/selenium_env/venv/bin/python"
[[ -x "$PY" ]] || PY="python3"
# 611: AI 使用量のいまの値を /ai-usage へ写す（この 30 分ごとの起動に相乗り・約2時間に1回・AI は呼ばない）。
# 画面は 3 時間より古い値を「古い」と出すので、それより短い間隔で写す。追従が止まる日も写せるよう先に置き、失敗しても追従は続ける
"$PY" scripts/jarvis_ai_usage_snapshot.py --push --min-interval-min 110 >/dev/null 2>>"${LOG_DIR}/sync.log" \
  || echo "# ai_usage_snapshot exit=$? (continue)" >>"${LOG_DIR}/sync.log"
# アイテム651: スカイダイブの設定と状態を /skydive へ写す（Mac の設定は読むだけ・AI は呼ばない・失敗しても追従は続ける）
"$PY" scripts/jarvis_skydive_snapshot.py --push >/dev/null 2>>"${LOG_DIR}/sync.log" \
  || echo "# skydive_snapshot exit=$? (continue)" >>"${LOG_DIR}/sync.log"
{
  echo "# $(date '+%Y-%m-%d %H:%M:%S %z')"
  # 公開リポに入れないファイル（config/private_paths.txt）は非公開リポへ写してから追従し、追従で消えた分を戻す
  "$PY" scripts/private_data_sync.py push || true
  "$PY" scripts/jarvis_main_checkout_sync.py --apply
  "$PY" scripts/private_data_sync.py restore || true
} >>"${LOG_DIR}/sync.log" 2>&1
