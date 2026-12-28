#!/bin/zsh
# install: Orca アイテムの答え → 判断ログ（owner_decisions）を30分おきに足す（2026-12-08）
# Orca の CLI（orca bot item list/show）を読むので、Orca が起動している Mac で動く。
# 書くのは owner_decisions への追加だけ（既存行は変えない・idem_key で二重を防ぐ）。
# main checkout（~/git-repos）から実行する。
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.matsunoma.jarvis.orca-item-decisions-sync"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
RUNNER="${REPO_DIR}/launchd/orca_item_decisions_sync_runner.sh"
INTERVAL="${ORCA_ITEM_DECISIONS_INTERVAL:-1800}"
if [[ ! -d "${REPO_DIR}/.git" ]]; then
  echo "main checkout から実行してください: ${REPO_DIR} は worktree です" >&2
  exit 1
fi
chmod +x "$RUNNER"
LOG_DIR="${HOME}/Library/Logs/jarvis_orca_item_decisions"
mkdir -p "$LOG_DIR"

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
  <integer>${INTERVAL}</integer>
  <key>RunAtLoad</key>
  <true/>
  <key>StandardOutPath</key>
  <string>${LOG_DIR}/launchd.out.log</string>
  <key>StandardErrorPath</key>
  <string>${LOG_DIR}/launchd.err.log</string>
</dict>
</plist>
PLIST_EOF

launchctl bootout "gui/$(id -u)/${LABEL}" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
launchctl enable "gui/$(id -u)/${LABEL}"
echo "installed ${LABEL} (every ${INTERVAL}s) → ${PLIST}"
echo "状態: ~/.local/share/jarvis/orca-item-decisions/state.json"
echo "manual: launchctl kickstart gui/$(id -u)/${LABEL}"
bash "$(dirname "${BASH_SOURCE[0]}")/../scripts/launchd_cleanmymac_check.sh" "$LABEL" || true
