#!/bin/bash
# Independent of producer: local evidence check and non-sensitive GHA heartbeat.
set -uo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PY="${JARVIS_PYTHON_MAC:-${HOME}/selenium_env/venv/bin/python}"
export PATH="/opt/homebrew/bin:/usr/local/bin:${PATH}"
today="$(TZ=Asia/Tokyo date +%F)"
[[ "$today" < 2027-01-05 || "$today" > 2027-01-18 ]] && exit 0
cd "$REPO_DIR"
health=ok
"$PY" scripts/jarvis_item746_shadow.py watch || health=failed
# This is a GHA workflow kick, not a Slack/mail/LINE message. No private evidence is uploaded.
gh workflow run item746-shadow-watch.yml --repo m19mhrts83-cyber/project-GE --ref main -f "health=$health" >/dev/null 2>&1 || exit 1
[[ "$health" == ok ]]
