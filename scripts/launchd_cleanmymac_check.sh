#!/bin/bash
# 自家製の起動エージェントが CleanMyMac の除外に足してあるかを、控えの一覧と照らして確かめる（アイテム710）。
# 除外リストそのものは暗号化されていて読めないので、控え（launchd/cleanmymac_excluded.txt）を見る。
#
# 使い方:
#   bash scripts/launchd_cleanmymac_check.sh            ~/Library/LaunchAgents の自家製を全部見る
#   bash scripts/launchd_cleanmymac_check.sh <ラベル>    その1つだけを見る
# 終了コード: 0=全部控えにある / 1=未登録がある / 2=控えが読めない・引数の誤り
# テスト用の差し替え: CLEANMYMAC_AGENTS_DIR / CLEANMYMAC_EXCLUDED_LIST
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AGENTS_DIR="${CLEANMYMAC_AGENTS_DIR:-$HOME/Library/LaunchAgents}"
LIST="${CLEANMYMAC_EXCLUDED_LIST:-$SCRIPT_DIR/../launchd/cleanmymac_excluded.txt}"

[[ $# -le 1 ]] || { echo "ラベルは1つだけ渡す" >&2; exit 2; }
[[ -r "$LIST" ]] || { echo "控えの一覧が読めない: $LIST" >&2; exit 2; }

missing=0
check() {
  if ! grep -qxF -- "$1" "$LIST"; then
    echo "CleanMyMac の除外に未登録: $1"
    missing=1
  fi
}

check_meeting_runtime() {
  # 固定先は plist と別の除外対象。画面で足した控えが無ければ知らせる。
  check '~/.local/share/jarvis/meeting'
}

if [[ $# -eq 1 ]]; then
  check "$1"
  [[ "$1" != "com.matsunoma.jarvis.meeting-auto" ]] || check_meeting_runtime
else
  for plist in "$AGENTS_DIR"/*.plist; do
    [[ -e "$plist" ]] || continue
    name="$(basename "$plist" .plist)"
    case "$name" in
      com.matsunoma.*|com.matsuno.*|com.jarvis.*|co.workstyle.*) check "$name" ;;
    esac
  done
  # plist 自体が消えても、固定先の除外漏れを見逃さない。
  check_meeting_runtime
fi
exit "$missing"
