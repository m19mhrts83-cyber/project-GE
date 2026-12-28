#!/bin/bash
# 会議録音の自動書き起こし（scripts/meeting_auto_handoff.py）を launchd に登録する（アイテム488）。
# 雛形 com.matsunoma.jarvis.meeting-auto.plist.template の __REPO__ と __HOME__ を実際の場所に置き換えて使う。
#
# 使い方:
#   bash launchd/install_meeting_auto_launchd.sh                    出来上がる plist を画面に出すだけ（登録しない）
#   bash launchd/install_meeting_auto_launchd.sh --plist-out FILE   ファイルに書き出すだけ（登録しない）
#   bash launchd/install_meeting_auto_launchd.sh --yes              ~/Library/LaunchAgents に置いて登録（入れ直しも同じ）
#   bash launchd/install_meeting_auto_launchd.sh --uninstall        止めて plist を消す（ログと台帳は残す）
# 登録は main の checkout から行う（作業用の worktree は消えるので断る）。
# ログ: ~/Library/Logs/jarvis_meeting_auto/
set -euo pipefail

LABEL="com.matsunoma.jarvis.meeting-auto"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
TEMPLATE="${SCRIPT_DIR}/${LABEL}.plist.template"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
DOMAIN="gui/$(id -u)"

# 置き換えは XML の記号（& や <）を含むパスでも壊れないように Python で行う
render() {
  /usr/bin/python3 - "$TEMPLATE" "$REPO_DIR" "$HOME" "$1" <<'PY'
import plistlib
import sys
from xml.sax.saxutils import escape

template, repo, home, out = sys.argv[1:]
with open(template, encoding="utf-8") as f:
    head, sep, body = f.read().partition("<plist ")
# 先頭の説明コメントは置き換えない
data = (head + sep + body.replace("__REPO__", escape(repo)).replace("__HOME__", escape(home))).encode("utf-8")
plistlib.loads(data)  # 読めない plist は書き出さない
if out == "-":
    sys.stdout.buffer.write(data)
else:
    with open(out, "wb") as f:
        f.write(data)
PY
}

case "${1:-}" in
  "")
    render -
    echo "表示だけ（登録していない）。登録は --yes" >&2
    ;;
  --plist-out)
    [[ -n "${2:-}" ]] || { echo "--plist-out には書き出し先が要る" >&2; exit 2; }
    render "$2"
    echo "書き出した: $2（登録していない）" >&2
    ;;
  --yes)
    if [[ -f "${REPO_DIR}/.git" ]]; then
      echo "登録しない: ここは作業用の worktree（${REPO_DIR}）。main の checkout から実行する" >&2
      exit 3
    fi
    # launchd はログのフォルダを作らず、見張るフォルダも先に要る
    mkdir -p "${HOME}/Library/LaunchAgents" "${HOME}/Library/Logs/jarvis_meeting_auto" "${HOME}/.jarvis_state/meeting/in"
    render "$PLIST"
    launchctl bootout "${DOMAIN}/${LABEL}" >/dev/null 2>&1 || true
    sleep 1
    launchctl enable "${DOMAIN}/${LABEL}" || true
    launchctl bootstrap "$DOMAIN" "$PLIST"
    echo "登録した: ${LABEL}（repo=${REPO_DIR}）"
    echo "ログ: ${HOME}/Library/Logs/jarvis_meeting_auto/"
    bash "$(dirname "${BASH_SOURCE[0]}")/../scripts/launchd_cleanmymac_check.sh" "$LABEL" || true
    ;;
  --uninstall)
    launchctl bootout "${DOMAIN}/${LABEL}" >/dev/null 2>&1 || true
    rm -f "$PLIST"
    echo "外した: ${LABEL}（ログと台帳は残した）"
    ;;
  *)
    echo "知らない指定: $1（使い方はこのファイルの先頭）" >&2
    exit 2
    ;;
esac
