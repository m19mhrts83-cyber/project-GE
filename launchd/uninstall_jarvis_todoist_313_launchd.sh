#!/bin/zsh
# 313 の定時2本（週の整理・閉じ漏れ検知）を外す（2026-12-05 318へ統合）。
# plist は消さず .disabled に名前を変えて残す（戻す時は mv で戻して launchctl bootstrap）。
set -euo pipefail
UID_VALUE="$(id -u)"
for LABEL in com.matsunoma.jarvis.todoist-313-digest com.matsunoma.jarvis.todoist-313-close-leak; do
  PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
  launchctl bootout "gui/${UID_VALUE}/${LABEL}" > /dev/null 2>&1 || true
  if [[ -f "$PLIST" ]]; then
    mv "$PLIST" "${PLIST}.disabled"
  fi
  echo "Disabled: ${LABEL}"
done
