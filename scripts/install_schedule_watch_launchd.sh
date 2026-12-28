#!/bin/zsh
# install: 定時の見張り（30分ごと・アイテム419。2026-12-11 松野さん了承）。設定は config/schedule_watch.yaml
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
# 差し替え: ラベルの頭
LABEL="com.matsunoma.jarvis.schedule-watch"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
RUNNER="${REPO_DIR}/launchd/schedule_watch_runner.sh"
chmod +x "$RUNNER"
mkdir -p "${HOME}/Library/Logs/jarvis_schedule_watch"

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
  <key>StartInterval</key>
  <integer>1800</integer>
  <key>RunAtLoad</key>
  <true/>
  <key>StandardOutPath</key>
  <string>${HOME}/Library/Logs/jarvis_schedule_watch/launchd.out.log</string>
  <key>StandardErrorPath</key>
  <string>${HOME}/Library/Logs/jarvis_schedule_watch/launchd.err.log</string>
</dict>
</plist>
PLIST_EOF

launchctl bootout "gui/$(id -u)/${LABEL}" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
launchctl enable "gui/$(id -u)/${LABEL}"
echo "installed ${LABEL} (30分ごと) → ${PLIST}"
echo "stop: JARVIS_SCHEDULE_WATCH_DISABLE=1 または launchctl bootout gui/$(id -u)/${LABEL}"
bash "$(dirname "${BASH_SOURCE[0]}")/launchd_cleanmymac_check.sh" "$LABEL" || true
