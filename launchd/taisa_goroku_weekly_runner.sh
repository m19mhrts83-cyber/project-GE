#!/bin/zsh
# 大佐語録の週1収集（土曜 07:30）。AI を呼ばない。直近14日を読み、新しい言葉だけ Supabase taisa_quotes に足す。
# 重複は quote_key で弾くので、取りこぼし後に2回走っても同じ言葉は増えない。
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PY="${HOME}/selenium_env/venv/bin/python"
LOG_DIR="${HOME}/Library/Logs/jarvis_taisa_goroku"
mkdir -p "$LOG_DIR"
LOG="${LOG_DIR}/weekly_$(date +%Y%m%d_%H%M%S).log"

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

{
  echo "# start $(date '+%Y-%m-%d %H:%M:%S %z')"
  set +e
  "$PY" -u "${REPO_DIR}/scripts/jarvis_taisa_goroku.py" --push
  rc=$?
  set -e
  echo "# end exit=${rc}"
} >>"$LOG" 2>&1
