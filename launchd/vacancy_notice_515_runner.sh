#!/bin/zsh
# 515 空室検知（毎日 8:10／18:10・2026-12-19 松野さん了承）。管理会社の解約通知メールを見る（読むだけ・AI なし）。
# 当たりがあった時だけ #ai-hub に1行＋その部屋の facts・図面・MAP の下書き。外れは何も出さない。
# 読めない時は exit 2（「当たりなし」にしない）。続けて失敗している間の最初の1回だけ #ops に1行。
# 登録・外し方・ログの場所: launchd/install_vacancy_notice_515_launchd.sh の先頭。画面の操作は使わない。
# 設定（物件名・送り主）は OneDrive。公開リポに置かない。Webhook は .env.jarvis_private（値はログに出さない）。
set -uo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"

# launchd 配下では、オンライン専用（未ダウンロード）の OneDrive ファイルを開くと
# 「Resource deadlock avoided」になる。実体化を有効にしてから自分を起動し直す（westudy_html_backup_runner.sh と同じ方式）
MATERIALIZE="${REPO_DIR}/scripts/macos_materialize_dataless.py"
if [[ -n "${VACANCY_NOTICE_MATERIALIZE_REEXEC:-}" ]]; then
  unset VACANCY_NOTICE_MATERIALIZE_REEXEC
elif [[ "$OSTYPE" == darwin* && -f "$MATERIALIZE" ]]; then
  export VACANCY_NOTICE_MATERIALIZE_REEXEC=1
  exec /usr/bin/python3 "$MATERIALIZE" /bin/zsh "${0:A}" "$@"
fi

cd "$REPO_DIR"
export PATH="$HOME/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
[ -f "${REPO_DIR}/.env.jarvis_private" ] && { emulate -R sh -c "set -a; . '${REPO_DIR}/.env.jarvis_private'; set +a" 2>/dev/null || true; }
[ "${VACANCY_NOTICE_DISABLE:-}" = "1" ] && { echo "# disabled (VACANCY_NOTICE_DISABLE=1)"; exit 0; }
PY="${JARVIS_PYTHON:-$HOME/selenium_env/venv/bin/python}"
if [ -z "${VACANCY_NOTICE_CONFIG:-}" ]; then
  # OneDrive の _道具_空室から募集図面_*/notice_config.json（一番新しい日付の物）
  setopt null_glob
  cands=("$HOME"/Library/CloudStorage/OneDrive-*/*/*/*/_道具_空室から募集図面_*/notice_config.json)
  [ ${#cands} -gt 0 ] && export VACANCY_NOTICE_CONFIG="${cands[-1]}"
fi
echo "# $(date '+%F %T') start"
"$PY" "$REPO_DIR/scripts/vacancy_notice_detect.py" --precheck --notify --draft
rc=$?
echo "# $(date '+%F %T') exit=$rc（0=新しい当たり 1=なし 2=読めない）"
# 当たりなし（1）は正常。launchd の失敗にしない
[ "$rc" -eq 1 ] && exit 0
exit "$rc"
