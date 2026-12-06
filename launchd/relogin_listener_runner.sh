#!/bin/zsh
# 再ログイン依頼の待ち受け（アイテム321 P2）。launchd から 1 分ごとに起動する想定。AI は呼ばない。
# 依頼が無ければ Supabase を 1 回読んで終わる。値（パスワード・コード）はログに出さない。
set -uo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LOG_DIR="${HOME}/Library/Logs/jarvis_relogin"
mkdir -p "$LOG_DIR"
PY="${HOME}/selenium_env/venv/bin/python"
ENV_FILE="${HOME}/git-repos/.env.jarvis_private"
[[ -f "$ENV_FILE" ]] || ENV_FILE="${REPO_DIR}/.env.jarvis_private"

if [[ "${JARVIS_RELOGIN_DISABLE:-}" == "1" ]]; then
  exit 0
fi
if [[ -f "$ENV_FILE" ]]; then
  set +u
  emulate -R sh -c "set -a; . '${ENV_FILE}'; set +a" 2>>"${LOG_DIR}/env_source.err.log" || true
  set -u
fi
if [[ "${JARVIS_RELOGIN_DISABLE:-}" == "1" ]]; then
  exit 0
fi

cd "$REPO_DIR"
# launchd 起動であることを監査に残す（chat.db のフルディスクアクセス確認の記録用）
export JARVIS_LAUNCHD=1
"$PY" scripts/jarvis_relogin_listener.py --once >>"${LOG_DIR}/listener.out.log" 2>>"${LOG_DIR}/listener.err.log"
exit 0
