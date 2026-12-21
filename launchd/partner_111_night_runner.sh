#!/bin/zsh
# 111 パートナー連絡整理係・夜枠（20:30 JST）
# ダッシュボードを開く → CHRLINE＋公式エクスポート → 更新時のみ Slack #report
# （計画どおり夜はダッシュボード同梱。SKIP したいときだけ JARVIS_PARTNER_111_SKIP_DASHBOARD=1）
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LOG_DIR="${HOME}/Library/Logs/jarvis_partner_111_night"
mkdir -p "$LOG_DIR"
STAMP="$(date +%Y%m%d_%H%M%S)"
LOG="${LOG_DIR}/night_${STAMP}.log"
# 定時の見張り（419）: この runner から来た回だけ本体が見た件数を書く（docs/AIエージェントチーム/73_）
export JARVIS_HEARTBEAT_JOB="launchd:jarvis.partner-111-night"

{
  echo "=== partner_111_night ${STAMP} ==="
  cd "$REPO_DIR"
  set -a
  # shellcheck disable=SC1091
  source "${REPO_DIR}/.env.jarvis_private"
  set +a
  PY="${HOME}/selenium_env/venv/bin/python"
  if [[ ! -x "$PY" ]]; then
    PY="python3"
  fi
  "$PY" scripts/jarvis_partner_night_pipeline.py --apply --push
  echo "exit=$?"
} 2>&1 | tee -a "$LOG"
