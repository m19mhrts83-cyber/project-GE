#!/bin/zsh
# 神大家AIナビのプログラム一式を、運営と共有の Dropbox（01_westudy/03_神大家AIナビ/01_ソースコード）へ書き出す（毎週）
# origin/main を取り出し → 秘密・会員情報の走査 → 成功したら前回分と入れ替え（最新1回分だけ）
# 止める: KAMIOOYA_NAVI_BACKUP_DISABLE=1 または launchctl bootout
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"

# launchd 配下で Dropbox のオンライン専用ファイルに触ると「Resource deadlock avoided」になるので、実体化を有効にして起動し直す
MATERIALIZE="${REPO_DIR}/scripts/macos_materialize_dataless.py"
if [[ -n "${KAMIOOYA_NAVI_MATERIALIZE_REEXEC:-}" ]]; then
  unset KAMIOOYA_NAVI_MATERIALIZE_REEXEC
elif [[ "$OSTYPE" == darwin* && -f "$MATERIALIZE" ]]; then
  export KAMIOOYA_NAVI_MATERIALIZE_REEXEC=1
  exec /usr/bin/python3 "$MATERIALIZE" /bin/zsh "${0:A}" "$@"
fi

cd "$REPO_DIR"
export PATH="$HOME/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
if [[ "${KAMIOOYA_NAVI_BACKUP_DISABLE:-0}" == "1" ]]; then
  echo "KAMIOOYA_NAVI_BACKUP_DISABLE=1 → skip"
  exit 0
fi

PY="${JARVIS_PYTHON:-$HOME/selenium_env/venv/bin/python}"
[[ -x "$PY" ]] || PY=python3

echo "start $(date '+%F %T')"
RC=0
"$PY" "$REPO_DIR/scripts/kamiooya_navi_dropbox_backup.py" "$@" || RC=$?
if [[ "$RC" != 0 ]]; then
  echo "failed $(date '+%F %T') exit=${RC}（3=走査で止めた。Dropbox は前回分のまま）" >&2
  exit "$RC"
fi
echo "done $(date '+%F %T')"
