#!/bin/zsh
# install: 116「ディオに依頼」の係（5 分ごとに起き、8〜21時だけ依頼を見て Orca のボットへ渡す）。
# 動く時間は config/mail_action_dio.yaml の worker.active_hours（スクリプト側で時間外は何もせず終わる）。入れた直後には走らせない。
# 止める: launchctl bootout "gui/$(id -u)/com.matsunoma.jarvis.mail-action-dio"（または .env に JARVIS_MAIL_ACTION_DIO=0）
# 【差し替え】LABEL は作った人の名前入り。人に渡す時は相手の名前に変える。
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.matsunoma.jarvis.mail-action-dio"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
RUNNER="${REPO_DIR}/launchd/mail_action_dio_runner.sh"
LOG_DIR="${HOME}/Library/Logs/jarvis_mail_action_dio"
mkdir -p "$LOG_DIR"
chmod +x "$RUNNER"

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
  <integer>300</integer>
  <key>StandardOutPath</key>
  <string>${LOG_DIR}/worker.out.log</string>
  <key>StandardErrorPath</key>
  <string>${LOG_DIR}/worker.err.log</string>
</dict>
</plist>
PLIST_EOF

launchctl bootout "gui/$(id -u)/${LABEL}" 2>/dev/null || true
sleep 1
launchctl bootstrap "gui/$(id -u)" "$PLIST"
launchctl enable "gui/$(id -u)/${LABEL}"
echo "installed ${LABEL} → ${PLIST}"
echo "logs: ${LOG_DIR}/worker.*.log"
bash "$(dirname "${BASH_SOURCE[0]}")/../scripts/launchd_cleanmymac_check.sh" "$LABEL" || true
