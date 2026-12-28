#!/bin/bash
# 515 空室検知（launchd/vacancy_notice_515_runner.sh）を launchd に登録する。毎日 8:10 と 18:10。
# 管理会社の解約通知メールを読み、新しい当たりがあった時だけ #ai-hub に1行と下書きを出す（AI なし）。
# 雛形 com.matsunoma.jarvis.vacancy-notice-515.plist.template の __REPO__ と __HOME__ を実際の場所に置き換えて使う。
#
# 使い方:
#   bash launchd/install_vacancy_notice_515_launchd.sh                    出来上がる plist を画面に出すだけ（登録しない）
#   bash launchd/install_vacancy_notice_515_launchd.sh --plist-out FILE   ファイルに書き出すだけ（登録しない）
#   bash launchd/install_vacancy_notice_515_launchd.sh --yes              ~/Library/LaunchAgents に置いて登録（入れ直しも同じ）
#   bash launchd/install_vacancy_notice_515_launchd.sh --uninstall        止めて plist を消す（ログと状態は残す）
# 登録は main の checkout から行う（作業用の worktree は消えるので断る）。
# 登録したまま休ませる: .env.jarvis_private に VACANCY_NOTICE_DISABLE=1
# ログ: ~/Library/Logs/jarvis_515/
set -euo pipefail

LABEL="com.matsunoma.jarvis.vacancy-notice-515"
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
    # launchd はログのフォルダを作らない
    mkdir -p "${HOME}/Library/LaunchAgents" "${HOME}/Library/Logs/jarvis_515"
    chmod +x "${REPO_DIR}/launchd/vacancy_notice_515_runner.sh"
    render "$PLIST"
    launchctl bootout "${DOMAIN}/${LABEL}" >/dev/null 2>&1 || true
    sleep 1
    launchctl enable "${DOMAIN}/${LABEL}" || true
    launchctl bootstrap "$DOMAIN" "$PLIST"
    echo "登録した: ${LABEL}（毎日 8:10／18:10・repo=${REPO_DIR}）"
    echo "ログ: ${HOME}/Library/Logs/jarvis_515/"
    bash "$(dirname "${BASH_SOURCE[0]}")/../scripts/launchd_cleanmymac_check.sh" "$LABEL" || true
    ;;
  --uninstall)
    launchctl bootout "${DOMAIN}/${LABEL}" >/dev/null 2>&1 || true
    rm -f "$PLIST"
    echo "外した: ${LABEL}（ログと状態は残した）"
    ;;
  *)
    echo "知らない指定: $1（使い方はこのファイルの先頭）" >&2
    exit 2
    ;;
esac
