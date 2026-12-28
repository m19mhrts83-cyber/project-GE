#!/bin/zsh
# install: 513 需給・ペルソナ材料係を平日 8:30 に（2026-12-26 松野さん決定）。
#   DEMAND_PERSONA_513_REPO=<本体の場所>  plist が呼ぶリポ（既定はこのスクリプトのリポ）
#   DEMAND_PERSONA_513_DRY_RUN=1          Slack に出さない形で登録（確かめ用。確かめたら付けずに登録し直す）
set -euo pipefail
REPO_DIR="${DEMAND_PERSONA_513_REPO:-$(cd "$(dirname "$0")/.." && pwd)}"
LABEL="com.matsunoma.jarvis.demand-persona-513"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
RUNNER="${REPO_DIR}/launchd/demand_persona_513_runner.sh"
[[ -f "$RUNNER" ]] && chmod +x "$RUNNER"
mkdir -p "${HOME}/Library/Logs/jarvis_demand_persona_513"
ENV_XML=""
if [[ "${DEMAND_PERSONA_513_DRY_RUN:-}" == "1" ]]; then
  ENV_XML="<key>EnvironmentVariables</key><dict><key>DEMAND_PERSONA_513_DRY_RUN</key><string>1</string></dict>"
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
  <array>
    <dict><key>Weekday</key><integer>1</integer><key>Hour</key><integer>8</integer><key>Minute</key><integer>30</integer></dict>
    <dict><key>Weekday</key><integer>2</integer><key>Hour</key><integer>8</integer><key>Minute</key><integer>30</integer></dict>
    <dict><key>Weekday</key><integer>3</integer><key>Hour</key><integer>8</integer><key>Minute</key><integer>30</integer></dict>
    <dict><key>Weekday</key><integer>4</integer><key>Hour</key><integer>8</integer><key>Minute</key><integer>30</integer></dict>
    <dict><key>Weekday</key><integer>5</integer><key>Hour</key><integer>8</integer><key>Minute</key><integer>30</integer></dict>
  </array>
  <key>StandardOutPath</key>
  <string>${HOME}/Library/Logs/jarvis_demand_persona_513/launchd.out.log</string>
  <key>StandardErrorPath</key>
  <string>${HOME}/Library/Logs/jarvis_demand_persona_513/launchd.err.log</string>
  ${ENV_XML}
</dict>
</plist>
PLIST_EOF

launchctl bootout "gui/$(id -u)/${LABEL}" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
launchctl enable "gui/$(id -u)/${LABEL}"
echo "installed ${LABEL} (平日8:30) → ${PLIST}"
echo "stop: JARVIS_DEMAND_PERSONA_513_DISABLE=1 または launchctl bootout gui/$(id -u)/${LABEL}"
bash "$(dirname "${BASH_SOURCE[0]}")/launchd_cleanmymac_check.sh" "$LABEL" || true
