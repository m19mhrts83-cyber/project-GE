#!/bin/zsh
# launchd の入口は維持。Python 側で通信待ち・取り込み・状態・復旧通知を分けて扱う。
# Python は checkout 前に本文を読み終えるため、実行中の origin/main 更新で台本が途切れない。
set -uo pipefail
export PATH="${HOME}/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
PY="${JARVIS_PYTHON:-${HOME}/selenium_env/venv/bin/python}"
exec "$PY" "${0:A:h:h}/scripts/kamiooya_application_runner.py" "$@"
