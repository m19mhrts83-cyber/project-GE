#!/bin/zsh
# install: 815オプチャ MD→DB→ダッシュボード＋添付の非公開保存（毎日 07:40 / 20:30 JST）
# main checkout（~/git-repos）から実行する。コードの固定コピーは指さない（2026-11-18 の添付停止の原因）。
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.matsunoma.jarvis.openchat-md-db-sync"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
RUNNER="${REPO_DIR}/launchd/openchat_md_db_sync_runner.sh"
# 本文の取込（RUNNER）→ 添付の保存、の順に動かす入口
RUNTIME="${REPO_DIR}/scripts/jarvis_openchat_daily_runtime.py"
PY="${HOME}/selenium_env/venv/bin/python"
# worktree を指すと、削除されたときに定時実行が止まる（worktree は .git がファイル）
if [[ ! -d "${REPO_DIR}/.git" ]]; then
  echo "main checkout から実行してください: ${REPO_DIR} は worktree です" >&2
  exit 1
fi
if [[ ! -x "$PY" ]]; then
  echo "Python がありません: $PY" >&2
  exit 1
fi
LOG_DIR="${HOME}/Library/Logs/jarvis_openchat_sync"
mkdir -p "$LOG_DIR"
chmod +x "$RUNNER"

cat >"$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>${PY}</string>
    <string>${RUNTIME}</string>
    <string>--repo-root</string>
    <string>${REPO_DIR}</string>
    <string>--code-root</string>
    <string>${REPO_DIR}</string>
  </array>
  <key>StartCalendarInterval</key>
  <array>
    <dict>
      <key>Hour</key>
      <integer>7</integer>
      <key>Minute</key>
      <integer>40</integer>
    </dict>
    <dict>
      <key>Hour</key>
      <integer>20</integer>
      <key>Minute</key>
      <integer>30</integer>
    </dict>
  </array>
  <key>RunAtLoad</key>
  <false/>
  <key>StandardOutPath</key>
  <string>${LOG_DIR}/launchd.out.log</string>
  <key>StandardErrorPath</key>
  <string>${LOG_DIR}/launchd.err.log</string>
</dict>
</plist>
EOF

launchctl bootout "gui/$(id -u)/${LABEL}" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
launchctl enable "gui/$(id -u)/${LABEL}"
echo "installed ${LABEL} (daily 07:40 / 20:30) → ${PLIST}"
echo "logs: ${LOG_DIR}/"
echo "manual: launchctl kickstart gui/$(id -u)/${LABEL}"
bash "$(dirname "${BASH_SOURCE[0]}")/../scripts/launchd_cleanmymac_check.sh" "$LABEL" || true
