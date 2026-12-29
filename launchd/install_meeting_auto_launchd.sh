#!/bin/bash
# 会議録音の自動書き起こし（scripts/meeting_auto_handoff.py）を launchd に登録する（アイテム488）。
# 雛形の __RUNTIME__ と __HOME__ を実際の場所に置き換えて使う。
#
# 使い方:
#   bash launchd/install_meeting_auto_launchd.sh                    出来上がる plist を画面に出すだけ（登録しない）
#   bash launchd/install_meeting_auto_launchd.sh --plist-out FILE   ファイルに書き出すだけ（登録しない）
#   bash launchd/install_meeting_auto_launchd.sh --yes              ~/Library/LaunchAgents に置いて登録（入れ直しも同じ）
#   bash launchd/install_meeting_auto_launchd.sh --uninstall        止めて plist を消す（ログと台帳は残す）
# 実行に必要な3本を固定先へ写す。配置元の checkout / worktree が消えても動く。
# 更新はマージ後の main から --yes を再実行する。ログと台帳は引き継ぐ。
# ログ: ~/Library/Logs/jarvis_meeting_auto/
set -euo pipefail

LABEL="com.matsunoma.jarvis.meeting-auto"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
TEMPLATE="${SCRIPT_DIR}/${LABEL}.plist.template"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
RUNTIME="${HOME}/.local/share/jarvis/meeting"
DOMAIN="gui/$(id -u)"

# 置き換えは XML の記号（& や <）を含むパスでも壊れないように Python で行う
render() {
  /usr/bin/python3 - "$TEMPLATE" "$RUNTIME" "$HOME" "$1" <<'PY'
import plistlib
import sys
from xml.sax.saxutils import escape

template, runtime, home, out = sys.argv[1:]
with open(template, encoding="utf-8") as f:
    head, sep, body = f.read().partition("<plist ")
# 先頭の説明コメントは置き換えない
data = (head + sep + body.replace("__RUNTIME__", escape(runtime)).replace("__HOME__", escape(home))).encode("utf-8")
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
    # 全部読み・構文確認してから写す。元が欠けた時は既存の稼働版を壊さない。
    /usr/bin/python3 - "$REPO_DIR" "$RUNTIME" <<'PY'
import os
from pathlib import Path
import sys
import tempfile

repo, runtime = map(Path, sys.argv[1:])
names = ("meeting_auto_handoff.py", "meeting_hq_transcribe.py", "jarvis_speaker_id_poc.py")
sources = {name: (repo / "scripts" / name).read_bytes() for name in names}
for name, data in sources.items():
    compile(data, name, "exec")
target = runtime / "scripts"
target.mkdir(parents=True, exist_ok=True)
for name, data in sources.items():
    fd, tmp = tempfile.mkstemp(dir=target, prefix=".install-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, 0o700)
        os.replace(tmp, target / name)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
PY
    # launchd はログのフォルダを作らず、見張るフォルダも先に要る
    mkdir -p "${HOME}/Library/LaunchAgents" "${HOME}/Library/Logs/jarvis_meeting_auto" "${HOME}/.jarvis_state/meeting/in"
    render "$PLIST"
    launchctl bootout "${DOMAIN}/${LABEL}" >/dev/null 2>&1 || true
    sleep 1
    launchctl enable "${DOMAIN}/${LABEL}" || true
    launchctl bootstrap "$DOMAIN" "$PLIST"
    echo "登録した: ${LABEL}（固定先=${RUNTIME}）"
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
