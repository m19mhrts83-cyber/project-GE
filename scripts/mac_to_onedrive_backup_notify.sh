#!/bin/zsh
# 失敗した時だけ #ops へ（既存の Webhook 投稿を使う・AI なし）。送れなくても記録は残る。
set -u
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
ENVF="$HOME/git-repos/.env.jarvis_private"
[[ -f "$ENVF" ]] && { set -a; . "$ENVF"; set +a; }
PY="${JARVIS_PYTHON:-/Users/matsunomasaharu2/selenium_env/venv/bin/python}"
"$PY" "$REPO_DIR/scripts/jarvis_slack_webhook_post.py" --channel ops --text "【ops】$1（記録: ~/Library/Logs/mac_onedrive_backup/backup.log）"
