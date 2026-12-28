#!/bin/zsh
# install: 神大家AIナビ 申込シートの取り込み（毎時 :05 ＋ Mac 起動・ログイン時に1回。12/21 松野さん「負荷が大きく増えないなら毎時」）
# 毎時に取り込むのは 2027-01-15 まで。1/16 からは runner が毎日1回（0:05 の回、眠っていれば起きた後の最初の回）だけ取り込む。
# plist は毎時のまま入れ替え不要。期限を変えるときは runner の KAMIOOYA_APPLICATION_SYNC_HOURLY_UNTIL の既定値（YYYY-MM-DD）を直す。
# 毎日 0:05 に戻すとき: KAMIOOYA_APPLICATION_SYNC_DAILY=1 sh launchd/install_kamiooya_application_sync_launchd.sh
# 自動承認のモードも plist に書く（既定 on＝本番。12/27 松野さん）。plist の指定は .env.jarvis_private より優先。
# 試し運転に戻すとき: KAMIOOYA_APPLICATION_AUTO_APPROVE=dry-run sh launchd/install_kamiooya_application_sync_launchd.sh（off も可）
# 専用 worktree（~/.jarvis_worktrees/kamiooya-application、origin/main を追う）を作り、
# launchd はその中の runner を動かす。~/git-repos の main（未コミットの変更あり）は使わない。
set -euo pipefail
MAIN_REPO="${HOME}/git-repos"
WT="${HOME}/.jarvis_worktrees/kamiooya-application"
LABEL="com.matsunoma.jarvis.kamiooya-application-sync"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
LOG_DIR="${HOME}/Library/Logs/kamiooya_application_sync"
AUTO_APPROVE="${KAMIOOYA_APPLICATION_AUTO_APPROVE:-on}"
case "$AUTO_APPROVE" in
  on|dry-run|off) ;;
  *) echo "KAMIOOYA_APPLICATION_AUTO_APPROVE は on / dry-run / off のどれか" >&2; exit 1 ;;
esac
mkdir -p "$LOG_DIR" "$(dirname "$WT")"

git -C "$MAIN_REPO" fetch -q origin main
if [[ ! -e "${WT}/.git" ]]; then
  git -C "$MAIN_REPO" worktree prune
  git -C "$MAIN_REPO" worktree add -q --detach "$WT" origin/main
else
  git -C "$WT" checkout -q -f --detach origin/main
fi
RUNNER="${WT}/launchd/kamiooya_application_sync_runner.sh"
[[ -f "$RUNNER" ]] || { echo "runner が origin/main にありません（PR マージ後に実行してください）: $RUNNER" >&2; exit 1; }

# Hour を書かなければ毎時 :05。毎日に戻すときだけ Hour=0 を入れる
HOUR_KEY=""
SCHEDULE="毎時 :05"
if [[ "${KAMIOOYA_APPLICATION_SYNC_DAILY:-0}" == "1" ]]; then
  HOUR_KEY=$'    <key>Hour</key>\n    <integer>0</integer>\n'
  SCHEDULE="毎日 0:05 JST"
fi

cat >"$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>EnvironmentVariables</key>
  <dict>
    <key>KAMIOOYA_APPLICATION_AUTO_APPROVE</key>
    <string>${AUTO_APPROVE}</string>
  </dict>
  <key>Label</key>
  <string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/zsh</string>
    <string>${RUNNER}</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict>
${HOUR_KEY}    <key>Minute</key>
    <integer>5</integer>
  </dict>
  <key>RunAtLoad</key>
  <true/>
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
echo "installed ${LABEL}（${SCHEDULE} ＋ 起動時。同じ時間帯に成功済みならスキップ。自動承認 ${AUTO_APPROVE}）→ ${PLIST}"
echo "worktree: ${WT}"
echo "logs: ${LOG_DIR}/sync.log"
bash "$(dirname "${BASH_SOURCE[0]}")/../scripts/launchd_cleanmymac_check.sh" "$LABEL" || true
