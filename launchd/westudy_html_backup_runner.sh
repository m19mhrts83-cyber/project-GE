#!/bin/zsh
# WeStudy HTML バックアップ（毎週）。止まった回があれば続きから再開し、終わったらソースコード一式も 01_ソースコード へ書き出す
# WeStudy の ID・パスワードは 1Password（config/op/westudy.env の場所）→ 無ければ .env。
# 認証だけ確かめる（取得しない）: westudy_html_backup_runner.sh --check-auth
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"

# launchd 配下では、オンライン専用（未ダウンロード）の Drive / OneDrive / Dropbox ファイルを開くと
# 「Resource deadlock avoided」になる。実体化を有効にしてから自分を起動し直す（子プロセスにも引き継がれる）
MATERIALIZE="${REPO_DIR}/scripts/macos_materialize_dataless.py"
if [[ -n "${WESTUDY_MATERIALIZE_REEXEC:-}" ]]; then
  unset WESTUDY_MATERIALIZE_REEXEC
elif [[ "$OSTYPE" == darwin* && -f "$MATERIALIZE" ]]; then
  export WESTUDY_MATERIALIZE_REEXEC=1
  exec /usr/bin/python3 "$MATERIALIZE" /bin/zsh "${0:A}" "$@"
fi

cd "$REPO_DIR"
export PATH="$HOME/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
if [[ "${WESTUDY_HTML_BACKUP_DISABLE:-0}" == "1" ]]; then
  echo "WESTUDY_HTML_BACKUP_DISABLE=1 → skip"
  exit 0
fi

# WeStudy の認証（週次の Drive アーカイブと同じ読み方）。WESTUDY_ENV_FILE を指定すると .env はそれを最初に読む
CHATBOT_ENV_REL="1c_神・大家さん倶楽部_AI推進/神・大家さん倶楽部情報Q&Aチャットボット/scripts/.env"
ENV_FILES=(
  ${WESTUDY_ENV_FILE:+"$WESTUDY_ENV_FILE"}
  "$HOME/Library/CloudStorage/OneDrive-個人用/215_神・大家さん倶楽部/C1_cursor/$CHATBOT_ENV_REL"
  "$REPO_DIR/215_kamiooya/C1_cursor/$CHATBOT_ENV_REL"
)
source "$REPO_DIR/scripts/westudy_credentials.sh"

load_credentials() {
  local rc=0
  westudy_load_credentials "$REPO_DIR/config/op/westudy.env" "${ENV_FILES[@]}" || rc=2
  print -rl -- "${westudy_cred_report[@]}"
  return "$rc"
}

case "${1:-}" in
  "") ;;
  --check-auth)
    RC=0
    load_credentials || RC=$?
    echo "# check-auth exit=${RC}"
    exit "$RC"
    ;;
  *)
    echo "usage: $0 [--check-auth]" >&2
    exit 64
    ;;
esac

if ! load_credentials; then
  echo "failed $(date '+%F %T') 認証を読めないので中止" >&2
  exit 2
fi

PY="${JARVIS_PYTHON:-$HOME/selenium_env/venv/bin/python}"
WORK_ROOT="$REPO_DIR/.jarvis_state/westudy_html_backup"
mkdir -p "$WORK_ROOT"

# 二重起動しない（launchd の取りこぼし実行と手動実行が重なったとき）
# 強制終了や電源断で残ったロックは外す（残ったままだと、以後の回が何もせず終了し続ける）
LOCK="$WORK_ROOT/.running"
if ! mkdir "$LOCK" 2>/dev/null; then
  holder="$(cat "$LOCK/pid" 2>/dev/null || true)"
  if [[ -n "$holder" ]] && kill -0 "$holder" 2>/dev/null; then
    echo "already running pid=$holder ($LOCK)"
    exit 0
  fi
  if pgrep -f 'westudy_html_backup\.py' >/dev/null 2>&1; then
    echo "already running ($LOCK)"
    exit 0
  fi
  echo "古いロックを外す ($LOCK)"
fi
mkdir -p "$LOCK"
echo $$ >"$LOCK/pid"
trap 'rm -f "$LOCK/pid"; rmdir "$LOCK" 2>/dev/null || true' EXIT

args=( --export-source )
# 途中で止まった回（_checkpoint.json が残っている作業フォルダ）があれば続きから
# (N/om) = 一致なしでもエラーにしない・フォルダだけ・新しい順
for d in "$WORK_ROOT"/2*(N/om); do
  if [[ -f "$d/_checkpoint.json" ]]; then
    args+=( --resume "${d:t}" )
    break
  fi
done

echo "start $(date '+%F %T') args=${args[*]}"
caffeinate -dimsu "$PY" "$REPO_DIR/scripts/westudy_html_backup.py" "${args[@]}"
echo "done $(date '+%F %T')"
