#!/bin/zsh
# install: Mac だけにある物を毎晩 3:30 に OneDrive へ写す（アイテム454）。AI なし。
# マージ後は ~/git-repos で再実行して、実行パスを main checkout に向け直す。
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.matsunoma.jarvis.mac-onedrive-backup"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
RUNNER="${REPO_DIR}/scripts/mac_to_onedrive_backup.sh"
chmod +x "$RUNNER" "${REPO_DIR}/scripts/mac_to_onedrive_backup_notify.sh"
mkdir -p "${HOME}/Library/Logs/mac_onedrive_backup"

cat >"$PLIST" <<PLIST_EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>${RUNNER}</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict><key>Hour</key><integer>3</integer><key>Minute</key><integer>30</integer></dict>
  <key>StandardOutPath</key>
  <string>${HOME}/Library/Logs/mac_onedrive_backup/launchd.out.log</string>
  <key>StandardErrorPath</key>
  <string>${HOME}/Library/Logs/mac_onedrive_backup/launchd.err.log</string>
</dict>
</plist>
PLIST_EOF

launchctl bootout "gui/$(id -u)/${LABEL}" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
launchctl enable "gui/$(id -u)/${LABEL}"
echo "installed ${LABEL} (毎晩 03:30) → ${PLIST}  実行: ${RUNNER}"
echo "stop: launchctl bootout gui/$(id -u)/${LABEL}"
bash "$(dirname "${BASH_SOURCE[0]}")/launchd_cleanmymac_check.sh" "$LABEL" || true
