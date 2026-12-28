#!/bin/zsh
# 再ログイン待ち受け（1 分ごと）を launchd に登録する。人が確認してから実行する（第 1 引数に yes）。
#   ./launchd/install_relogin_listener_launchd.sh yes
# 外す: launchctl bootout gui/$(id -u)/com.matsunoma.jarvis.relogin-listener && rm ~/Library/LaunchAgents/com.matsunoma.jarvis.relogin-listener.plist
set -euo pipefail
if [[ "${1:-}" != "yes" ]]; then
  echo "登録しません。実行するなら: $0 yes" >&2
  exit 2
fi
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.matsunoma.jarvis.relogin-listener"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
RUNNER="${REPO_DIR}/launchd/relogin_listener_runner.sh"
mkdir -p "${HOME}/Library/Logs/jarvis_relogin"
chmod +x "$RUNNER"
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
  <key>StartInterval</key>
  <integer>60</integer>
  <key>RunAtLoad</key>
  <false/>
  <key>StandardOutPath</key>
  <string>${HOME}/Library/Logs/jarvis_relogin/launchd.out.log</string>
  <key>StandardErrorPath</key>
  <string>${HOME}/Library/Logs/jarvis_relogin/launchd.err.log</string>
</dict>
</plist>
PLISTEOF
launchctl bootout "gui/$(id -u)/${LABEL}" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "登録しました: ${LABEL}（1分ごと）"
bash "$(dirname "${BASH_SOURCE[0]}")/../scripts/launchd_cleanmymac_check.sh" "$LABEL" || true
