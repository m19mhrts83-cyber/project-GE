#!/bin/zsh
# uninstall: 家賃入金照合
set -euo pipefail
LABEL="com.matsunoma.jarvis.rent-deposit-check"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
launchctl bootout "gui/$(id -u)/${LABEL}" 2>/dev/null || true
rm -f "$PLIST"
echo "uninstalled ${LABEL}"
