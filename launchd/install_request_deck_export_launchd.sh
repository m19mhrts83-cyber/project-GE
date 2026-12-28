#!/bin/zsh
# install: 依頼デッキ（アイテム492）の deck.json を5分おきに書き出す（2026-12-13）
# Orca のアイテム（bot-items.sqlite を読み取り専用）と Supabase の動いている物件を読む。書くのは
# ~/.jarvis_state/request_deck/deck.json だけ（リポ・Slack・Supabase には書かない）。
# main checkout（~/git-repos）から実行する。読み込み（この台本の実行）は大佐がする。
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.matsunoma.jarvis.request-deck-export"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
RUNNER="${REPO_DIR}/launchd/request_deck_export_runner.sh"
INTERVAL="${REQUEST_DECK_INTERVAL:-300}"
if [[ ! -d "${REPO_DIR}/.git" ]]; then
  echo "main checkout から実行してください: ${REPO_DIR} は worktree です" >&2
  exit 1
fi
chmod +x "$RUNNER"
LOG_DIR="${HOME}/Library/Logs/jarvis_request_deck"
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
echo "出力: ~/.jarvis_state/request_deck/deck.json ・ログ: ${LOG_DIR}"
echo "manual: launchctl kickstart gui/$(id -u)/${LABEL}"
bash "$(dirname "${BASH_SOURCE[0]}")/../scripts/launchd_cleanmymac_check.sh" "$LABEL" || true
