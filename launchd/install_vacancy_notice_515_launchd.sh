#!/bin/zsh
# install: 515 空室検知（毎日 8:10／18:10）。plist はリポの launchd/ の物を ~/Library/LaunchAgents へ写して登録する。
# 走らせるのは ~/git-repos（main の checkout）の runner。マージして main を追従してから使う。
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.matsunoma.jarvis.vacancy-notice-515"
SRC="${REPO_DIR}/launchd/${LABEL}.plist"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
mkdir -p "${HOME}/Library/Logs/jarvis_515"
chmod +x "${REPO_DIR}/launchd/vacancy_notice_515_runner.sh"
plutil -lint "$SRC" >/dev/null
cp "$SRC" "$PLIST"
launchctl bootout "gui/$(id -u)/${LABEL}" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
launchctl enable "gui/$(id -u)/${LABEL}"
echo "installed ${LABEL}（毎日 8:10／18:10）→ ${PLIST}"
echo "logs: ${HOME}/Library/Logs/jarvis_515/"
echo "手動: ${REPO_DIR}/launchd/vacancy_notice_515_runner.sh"
echo "止める: launchctl bootout gui/\$(id -u)/${LABEL}（一時停止は VACANCY_NOTICE_DISABLE=1）"
