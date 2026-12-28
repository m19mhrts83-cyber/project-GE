#!/bin/zsh
# install: 115 修繕進捗要約係を毎日 10:30 に（2026-12-25 松野さん決定）。
#   REPAIR_SUMMARY_115_REPO=<本体の場所>  plist が呼ぶリポ（既定はこのスクリプトのリポ）
#   REPAIR_SUMMARY_115_DRY_RUN=1          Slack に出さない形で登録（確かめ用。確かめたら付けずに登録し直す）
set -euo pipefail
REPO_DIR="${REPAIR_SUMMARY_115_REPO:-$(cd "$(dirname "$0")/.." && pwd)}"
LABEL="com.matsunoma.jarvis.repair-summary-115"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
RUNNER="${REPO_DIR}/launchd/repair_summary_115_runner.sh"
[[ -f "$RUNNER" ]] && chmod +x "$RUNNER"
mkdir -p "${HOME}/Library/Logs/jarvis_repair_summary_115"
ENV_XML=""
if [[ "${REPAIR_SUMMARY_115_DRY_RUN:-}" == "1" ]]; then
  ENV_XML="<key>EnvironmentVariables</key><dict><key>REPAIR_SUMMARY_115_DRY_RUN</key><string>1</string></dict>"
fi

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
  <dict>
    <key>Hour</key>
    <integer>10</integer>
    <key>Minute</key>
    <integer>30</integer>
  </dict>
  <key>StandardOutPath</key>
  <string>${HOME}/Library/Logs/jarvis_repair_summary_115/launchd.out.log</string>
  <key>StandardErrorPath</key>
  <string>${HOME}/Library/Logs/jarvis_repair_summary_115/launchd.err.log</string>
  ${ENV_XML}
</dict>
</plist>
PLIST_EOF

launchctl bootout "gui/$(id -u)/${LABEL}" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
launchctl enable "gui/$(id -u)/${LABEL}"
echo "installed ${LABEL} (毎日10:30) → ${PLIST}"
echo "stop: JARVIS_REPAIR_SUMMARY_115_DISABLE=1 または launchctl bootout gui/$(id -u)/${LABEL}"
bash "$(dirname "${BASH_SOURCE[0]}")/launchd_cleanmymac_check.sh" "$LABEL" || true
