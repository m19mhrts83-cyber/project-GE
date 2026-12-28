#!/bin/zsh
# install: オプチャ 登録済みスレッドの週1巡回（日曜 13:10 JST・2026-12-08 松野さん決定）
# 通知に出ない古いスレッドへの返信を 30 日の期限内に拾う。本数・間隔は
# scripts/jarvis_openchat_thread_rotation.py の【差し替え】で決める（ここでは時刻だけ）。
# 毎日の回（07:40 / 20:30）と同じロックを取るので、重なっても同時には走らない。
# main checkout（~/git-repos）から実行する。登録・有効化は松野さんの確認後に行う。
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.matsunoma.jarvis.openchat-thread-rotation"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
SCRIPT="${REPO_DIR}/scripts/jarvis_openchat_thread_rotation.py"
PY="${HOME}/selenium_env/venv/bin/python"
WEEKDAY="${OPENCHAT_ROTATION_WEEKDAY:-0}"  # 0=日曜
HOUR="${OPENCHAT_ROTATION_HOUR:-13}"
MINUTE="${OPENCHAT_ROTATION_MINUTE:-10}"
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

cat >"$PLIST" <<PLIST_EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>${PY}</string>
    <string>${SCRIPT}</string>
    <string>--repo-root</string>
    <string>${REPO_DIR}</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Weekday</key>
    <integer>${WEEKDAY}</integer>
    <key>Hour</key>
    <integer>${HOUR}</integer>
    <key>Minute</key>
    <integer>${MINUTE}</integer>
  </dict>
  <key>RunAtLoad</key>
  <false/>
  <key>StandardOutPath</key>
  <string>${LOG_DIR}/rotation.launchd.out.log</string>
  <key>StandardErrorPath</key>
  <string>${LOG_DIR}/rotation.launchd.err.log</string>
</dict>
</plist>
PLIST_EOF

launchctl bootout "gui/$(id -u)/${LABEL}" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
launchctl enable "gui/$(id -u)/${LABEL}"
echo "installed ${LABEL} (weekday=${WEEKDAY} ${HOUR}:${MINUTE}) → ${PLIST}"
echo "状態: ~/.local/share/jarvis/openchat-ops/thread_rotation_health.json"
echo "manual: launchctl kickstart gui/$(id -u)/${LABEL}"
bash "$(dirname "${BASH_SOURCE[0]}")/../scripts/launchd_cleanmymac_check.sh" "$LABEL" || true
