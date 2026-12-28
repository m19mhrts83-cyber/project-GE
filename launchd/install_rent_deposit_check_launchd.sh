#!/bin/zsh
# install: 家賃入金照合（毎月 3日・15日 10:20）。送信なし・下書きまで
set -euo pipefail

# ── 差し替え（環境で変わる所）──
DAYS=(3 15)       # 差し替え: 実行日（初旬・中旬）
HOUR=10; MINUTE=20 # 差し替え: 時刻（既存の定時と重ならない帯）
# ──────────────────────────────

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.matsunoma.jarvis.rent-deposit-check"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
RUNNER="${REPO_DIR}/launchd/rent_deposit_check_runner.sh"
LOG_DIR="${HOME}/Library/Logs/jarvis_rent_deposit"
mkdir -p "$LOG_DIR"
chmod +x "$RUNNER"

INTERVALS=""
for d in "${DAYS[@]}"; do
  INTERVALS+="    <dict><key>Day</key><integer>${d}</integer><key>Hour</key><integer>${HOUR}</integer><key>Minute</key><integer>${MINUTE}</integer></dict>
"
done

cat >"$PLIST" <<PLISTEOF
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
${INTERVALS}  </array>
  <key>StandardOutPath</key>
  <string>${LOG_DIR}/launchd.out.log</string>
  <key>StandardErrorPath</key>
  <string>${LOG_DIR}/launchd.err.log</string>
</dict>
</plist>
PLISTEOF

launchctl bootout "gui/$(id -u)/${LABEL}" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
launchctl enable "gui/$(id -u)/${LABEL}"
echo "installed ${LABEL} (毎月 ${DAYS[*]} 日 ${HOUR}:${MINUTE}) → ${PLIST}"
echo "logs: ${LOG_DIR}/"
echo "無効化: JARVIS_RENT_CHECK_DISABLE=1 / launchd/uninstall_rent_deposit_check_launchd.sh"
bash "$(dirname "${BASH_SOURCE[0]}")/../scripts/launchd_cleanmymac_check.sh" "$LABEL" || true
