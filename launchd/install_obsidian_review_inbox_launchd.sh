#!/bin/zsh
# Install ChatGPT review and read polling (every minute, Mac outbound-only).
set -euo pipefail
# Usage: $0 [--reads-only] [--hold-date YYYY-MM-DD]... [--no-ogd-push]
MODE_ARG=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --reads-only|--no-ogd-push)
      MODE_ARG="${MODE_ARG}<string>$1</string>"; shift ;;
    --hold-date)
      if [[ $# -lt 2 || ! "$2" =~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' ]]; then
        echo "--hold-date needs YYYY-MM-DD" >&2; exit 2
      fi
      MODE_ARG="${MODE_ARG}<string>--hold-date</string><string>$2</string>"; shift 2 ;;
    *)
      echo "usage: $0 [--reads-only] [--hold-date YYYY-MM-DD]... [--no-ogd-push]" >&2
      exit 2 ;;
  esac
done
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.matsunoma.jarvis.obsidian-review-inbox"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
RUNNER="${REPO_DIR}/launchd/obsidian_review_inbox_runner.sh"
chmod +x "$RUNNER"
mkdir -p "${HOME}/Library/Logs/jarvis_obsidian_review" "${HOME}/Library/LaunchAgents"

cat >"$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array><string>${RUNNER}</string>${MODE_ARG}</array>
  <key>StartInterval</key><integer>60</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>${HOME}/Library/Logs/jarvis_obsidian_review/launchd.out.log</string>
  <key>StandardErrorPath</key><string>${HOME}/Library/Logs/jarvis_obsidian_review/launchd.err.log</string>
</dict>
</plist>
EOF

launchctl bootout "gui/$(id -u)/${LABEL}" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
launchctl enable "gui/$(id -u)/${LABEL}"
echo "installed ${LABEL} (every 60s) → ${PLIST}"
bash "$(dirname "${BASH_SOURCE[0]}")/../scripts/launchd_cleanmymac_check.sh" "$LABEL" || true
