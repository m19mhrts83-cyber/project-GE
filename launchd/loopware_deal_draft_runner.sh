#!/bin/zsh
# ループウェア /deals の「問合せ下書き」依頼を拾い、既存テンプレ（AI なし）で下書きを作る（アイテム307）。
# 送信はしない（build_preview だけ。送るのは既存の了承の流れ）。15分ごと（launchd）。
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PY="${HOME}/selenium_env/venv/bin/python"
cd "$REPO_DIR"
if [[ -f "${REPO_DIR}/.env.jarvis_private" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${REPO_DIR}/.env.jarvis_private"
  set +a
fi
echo "# $(date '+%Y-%m-%dT%H:%M:%S%z') draft-inquiry start"
"$PY" "${REPO_DIR}/scripts/loopware_deal_requests.py" draft-inquiry --limit 5
echo "# $(date '+%Y-%m-%dT%H:%M:%S%z') draft-inquiry end"
