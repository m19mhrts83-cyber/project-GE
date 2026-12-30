#!/bin/zsh
# install: 811 ダッシュボード受け入れ係を毎日 17:45 に（本番の範囲は見張りと記録だけ・2026-12-31 松野さん。時刻は仮置き）。
#   DASHBOARD_811_REPO=<本体の場所>  plist が呼ぶリポ（既定はこのスクリプトのリポ）
# 登録は main の checkout から行う（作業用の worktree は消えるので断る）。
set -euo pipefail
REPO_DIR="${DASHBOARD_811_REPO:-$(cd "$(dirname "$0")/.." && pwd)}"
LABEL="com.matsunoma.jarvis.dashboard-acceptance-811"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
RUNNER="${REPO_DIR}/launchd/dashboard_acceptance_811_runner.sh"
if [[ -f "${REPO_DIR}/.git" ]]; then
  echo "登録しない: ここは作業用の worktree（${REPO_DIR}）。main の checkout から実行する" >&2
  exit 3
fi
[[ -f "$RUNNER" ]] || { echo "登録しない: ランナーが無い（${RUNNER}）" >&2; exit 3; }
chmod +x "$RUNNER"
mkdir -p "${HOME}/Library/LaunchAgents" "${HOME}/Library/Logs/jarvis_dashboard_acceptance_811"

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
    <integer>17</integer>
    <key>Minute</key>
    <integer>45</integer>
  </dict>
  <key>StandardOutPath</key>
  <string>${HOME}/Library/Logs/jarvis_dashboard_acceptance_811/launchd.out.log</string>
  <key>StandardErrorPath</key>
  <string>${HOME}/Library/Logs/jarvis_dashboard_acceptance_811/launchd.err.log</string>
</dict>
</plist>
PLIST_EOF

launchctl bootout "gui/$(id -u)/${LABEL}" 2>/dev/null || true
launchctl enable "gui/$(id -u)/${LABEL}" || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "installed ${LABEL} (毎日17:45) → ${PLIST}"
echo "stop: launchctl bootout gui/$(id -u)/${LABEL}"
bash "$(dirname "${BASH_SOURCE[0]}")/launchd_cleanmymac_check.sh" "$LABEL" || true
