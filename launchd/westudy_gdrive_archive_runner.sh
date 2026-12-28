#!/bin/zsh
# WeStudy 自分用アーカイブ（Google Drive・本文＋添付）の週次更新。
#
# 何をする: ProgramCode/alfred_python/westudy_forum_all.py を --force --save-attachments --strict で1回呼び、
#   フォーラム全板の CSV と添付を <アーカイブ>/runs/archive へ、完了の記録を <アーカイブ>/state へ置く。
#   GHA の CSV→Supabase/Raimo とは別。画像は CI に載せない。
# いつ動く: 日曜 08:00（launchd/install_westudy_gdrive_archive_launchd.sh が登録）。
#   取りこぼしは朝の Mac 更新（scripts/jarvis_morning_mac_refresh.py）が拾う。
# 前提: Mac・Google Drive for desktop・Chrome・selenium と requests の入った Python。
# 結果: .jarvis_state/westudy_gdrive_weekly.json（朝の更新と週次の見張りが読むので場所は固定）と、
#   <ログ置き場>/archive_YYYYMMDD_HHMMSS.log
#
# 画面: 出さない（headless）。--headless=new の Chrome なので、画面ロック中でもログイン中のセッションなら動く。
#   画面操作・ロック解除・OTP は無い。環境に HEADLESS=0 が残っていても引き継がず、
#   画面を見たい時だけ WESTUDY_ARCHIVE_HEADLESS=0 を付ける。
#   できないのは、スリープ中の実行（次に開いた朝に追いつく）と、サイトが追加認証を求めた時のログイン（失敗として残る）。
# 秘密: WeStudy の ID・パスワードは 1Password（config/op/westudy.env の場所）→ 無ければ .env。
#   読み方は scripts/westudy_credentials.sh。値は出さない。
#
# 設定（どれも任意。環境変数 → 秘密の .env の順。見本: config/westudy_gdrive_archive_runner.example.env）:
#   WESTUDY_ARCHIVE_DIR             アーカイブのフォルダ。無ければ、下のアカウントの
#                                   マイドライブ/215_神大家_WeStudyスクレイプ
#   WESTUDY_ARCHIVE_GDRIVE_ACCOUNT  Google Drive のアカウント。無ければ GMAIL_ADMIN_EMAIL、それも無ければ
#                                   GoogleDrive-* から上のフォルダがある所を探す（2つ以上あれば選ばずに止まる）
#   WESTUDY_ARCHIVE_PYTHON          使う Python。無ければ JARVIS_PYTHON、$HOME/selenium_env/venv/bin/python
#   WESTUDY_ARCHIVE_LOG_DIR         ログ置き場（既定: $HOME/Library/Logs/jarvis_westudy_gdrive）
#   WESTUDY_ARCHIVE_HEADLESS        0 で Chrome の画面を出す（既定: 1）
#   WESTUDY_ENV_FILE                WeStudy の ID・パスワードの .env（最初に読む）。無ければ従来の2か所
#   JARVIS_ONEDRIVE_ROOT            従来の .env を探す OneDrive（既定: $HOME/Library/CloudStorage/OneDrive-個人用）
#   JARVIS_WESTUDY_GDRIVE_WEEKLY_DISABLE=1  何もせず終わる
#   JARVIS_PRIVATE_ENV_FILE         秘密の .env（環境変数だけ。既定: <リポ>/.env.jarvis_private。無くても続ける）。
#                                   上の名前だけを拾い、ほかの値は Chrome などの子プロセスへ渡さない
#
# 実行例（リポのどこからでも）:
#   launchd/westudy_gdrive_archive_runner.sh --dry-run      # 設定の確かめだけ（取得しない・何も書かない）
#   launchd/westudy_gdrive_archive_runner.sh --check-auth   # 認証だけ確かめる（取得しない・state も書かない）
#   launchd/westudy_gdrive_archive_runner.sh                # 本番（取得して Drive に書く）
# 終了コード: 0 成功・止めている・実行中／2 Drive か認証が無い、または取れていない板がある／64 引数違い
# テスト: scripts/tests/test_westudy_gdrive_archive_runner.py・test_westudy_credentials.py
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

# 個別設定。秘密の .env は別プロセスで読み、下の名前だけを受け取る（環境変数にある値が優先）
SETTING_KEYS=(
  WESTUDY_ARCHIVE_DIR WESTUDY_ARCHIVE_GDRIVE_ACCOUNT GMAIL_ADMIN_EMAIL
  WESTUDY_ARCHIVE_PYTHON JARVIS_PYTHON WESTUDY_ARCHIVE_LOG_DIR WESTUDY_ARCHIVE_HEADLESS
  WESTUDY_ENV_FILE JARVIS_ONEDRIVE_ROOT JARVIS_WESTUDY_GDRIVE_WEEKLY_DISABLE
)
PRIVATE_ENV="${JARVIS_PRIVATE_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}"
PRIVATE_ENV_STATE="無し（読まずに続ける）"

load_settings() {
  local line key out
  [[ -f "$PRIVATE_ENV" ]] || return 0
  out="$(
    set +eu
    emulate -R sh -c '. "$PRIVATE_ENV"' >/dev/null 2>&1
    for key in "${SETTING_KEYS[@]}"; do print -r -- "${key}=${(P)key}"; done
    print -r -- "#end"
  )" || true
  if [[ "$out" != *"#end" ]]; then
    PRIVATE_ENV_STATE="最後まで読めない（使わずに続ける）"
    return 0
  fi
  for line in "${(@f)out}"; do
    key="${line%%=*}"
    (( ${SETTING_KEYS[(Ie)$key]} )) || continue
    [[ -n "${(P)key:-}" ]] || typeset -g "${key}=${line#*=}"
  done
  PRIVATE_ENV_STATE="読込済み・値は出さない"
}

# 先頭の ~/ をホームに直す
expand_home() { print -r -- "${1/#\~\//${HOME}/}"; }
# 表示用: Drive のアカウントを伏せる
mask_account() { print -r -- "$1" | sed -E 's#GoogleDrive-[^/]+#GoogleDrive-…#g'; }

ARCHIVE_REL="マイドライブ/215_神大家_WeStudyスクレイプ"

# DRIVE（アーカイブのフォルダ）を決める。決められない・無い時は DRIVE_ERROR に理由を入れて 1
resolve_drive() {
  local cloud="${HOME}/Library/CloudStorage" account
  local -a found
  DRIVE="" DRIVE_ERROR=""
  account="${WESTUDY_ARCHIVE_GDRIVE_ACCOUNT:-${GMAIL_ADMIN_EMAIL:-}}"
  if [[ -n "${WESTUDY_ARCHIVE_DIR:-}" ]]; then
    DRIVE="$(expand_home "$WESTUDY_ARCHIVE_DIR")"
  elif [[ -n "$account" ]]; then
    DRIVE="${cloud}/GoogleDrive-${account}/${ARCHIVE_REL}"
  else
    found=("$cloud"/GoogleDrive-*/"$ARCHIVE_REL"(N/))
    if (( ${#found} > 1 )); then
      DRIVE_ERROR="アーカイブのフォルダが ${#found} つの Drive にある（WESTUDY_ARCHIVE_GDRIVE_ACCOUNT か WESTUDY_ARCHIVE_DIR で指定）"
      return 1
    fi
    DRIVE="${found[1]:-${cloud}/GoogleDrive-*/${ARCHIVE_REL}}"
  fi
  if [[ ! -d "$DRIVE" ]]; then
    DRIVE_ERROR="Drive 未マウントかフォルダ無し: $(mask_account "$DRIVE")"
    return 1
  fi
}

load_settings
PY="$(expand_home "${WESTUDY_ARCHIVE_PYTHON:-${JARVIS_PYTHON:-${HOME}/selenium_env/venv/bin/python}}")"
SCRAPER="${REPO_DIR}/ProgramCode/alfred_python/westudy_forum_all.py"
LOG_DIR="$(expand_home "${WESTUDY_ARCHIVE_LOG_DIR:-${HOME}/Library/Logs/jarvis_westudy_gdrive}")"
STATE_JSON="${REPO_DIR}/.jarvis_state/westudy_gdrive_weekly.json"
SHOW_HEADLESS="${WESTUDY_ARCHIVE_HEADLESS:-1}"
resolve_drive || true
OUT="${DRIVE:+${DRIVE}/runs/archive}"
STATE_DIR="${DRIVE:+${DRIVE}/state}"

CHATBOT_ENV_REL="1c_神・大家さん倶楽部_AI推進/神・大家さん倶楽部情報Q&Aチャットボット/scripts/.env"
ONEDRIVE_ROOT="$(expand_home "${JARVIS_ONEDRIVE_ROOT:-${HOME}/Library/CloudStorage/OneDrive-個人用}")"
ENV_FILES=(
  "${ONEDRIVE_ROOT}/215_神・大家さん倶楽部/C1_cursor/${CHATBOT_ENV_REL}"
  "${REPO_DIR}/215_kamiooya/C1_cursor/${CHATBOT_ENV_REL}"
)
[[ -n "${WESTUDY_ENV_FILE:-}" ]] && ENV_FILES=("$(expand_home "$WESTUDY_ENV_FILE")" "${ENV_FILES[@]}")

OP_REF_FILE="${REPO_DIR}/config/op/westudy.env"
source "${REPO_DIR}/scripts/westudy_credentials.sh"

load_credentials() {
  westudy_load_credentials "$OP_REF_FILE" "${ENV_FILES[@]}"
}

case "${1:-}" in
  "") ;;
  --check-auth)
    RC=0
    load_credentials || RC=2
    print -rl -- "${westudy_cred_report[@]}"
    echo "# check-auth exit=${RC}"
    exit "$RC"
    ;;
  --dry-run)
    echo "westudy_gdrive_archive_runner: dry-run（取得しない・何も書かない）"
    echo "  env: ${PRIVATE_ENV}（${PRIVATE_ENV_STATE}）"
    echo "  python: ${PY}$([[ -x "$PY" ]] || echo '（実行できない）')"
    echo "  archive: ${DRIVE_ERROR:-$(mask_account "$DRIVE")}"
    echo "  log: ${LOG_DIR}"
    echo "  headless: ${SHOW_HEADLESS}"
    echo "  disable: ${JARVIS_WESTUDY_GDRIVE_WEEKLY_DISABLE:-0}"
    [[ -z "$DRIVE_ERROR" && -x "$PY" ]] || exit 2
    exit 0
    ;;
  *)
    echo "usage: $0 [--dry-run|--check-auth]" >&2
    exit 64
    ;;
esac

mkdir -p "$LOG_DIR" "${REPO_DIR}/.jarvis_state"
STAMP="$(date +%Y%m%d_%H%M%S)"
LOG="${LOG_DIR}/archive_${STAMP}.log"

write_state() {
  local started="$1" finished="$2" exitc="$3"
  /usr/bin/python3 - "$STATE_JSON" "$started" "$finished" "$exitc" "$OUT" <<'PY'
import json, sys
from pathlib import Path
path, started, finished, exitc, out = sys.argv[1:6]
p = Path(path)
data = {}
if p.is_file():
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        data = {}
from datetime import datetime
from zoneinfo import ZoneInfo
now = datetime.now(ZoneInfo("Asia/Tokyo")).strftime("%Y-%m-%dT%H:%M:%S%z")
data.update({
    "last_started_at": started or data.get("last_started_at"),
    "last_finished_at": finished or None,
    "last_exit": int(exitc) if exitc != "" else data.get("last_exit"),
    "last_output": out,
    "updated_at": now,
})
if exitc != "":
    try:
        code = int(exitc)
    except ValueError:
        code = 1
    if code == 0:
        data["last_ok"] = True
        data["last_success_at"] = finished or now
        data["last_error"] = None
    else:
        data["last_ok"] = False
        data["last_error"] = f"exit={code}"
        data["last_error_at"] = finished or now
p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
}

if [[ "${JARVIS_WESTUDY_GDRIVE_WEEKLY_DISABLE:-}" == "1" ]]; then
  echo "# skip disabled $(date '+%Y-%m-%d %H:%M:%S')" >>"$LOG"
  exit 0
fi

if pgrep -f 'westudy_forum_all.py' >/dev/null 2>&1; then
  echo "# skip already running $(date '+%Y-%m-%d %H:%M:%S')" >>"$LOG"
  exit 0
fi

if [[ -n "$DRIVE_ERROR" ]]; then
  echo "# ${DRIVE_ERROR}" | tee -a "$LOG" >&2
  write_state "$(date '+%Y-%m-%dT%H:%M:%S+09:00')" "$(date '+%Y-%m-%dT%H:%M:%S+09:00')" 2
  exit 2
fi
# Drive があるのを確かめてから作る（先に作ると、未マウントの時にただのフォルダができる）
mkdir -p "$OUT" "$STATE_DIR"

if load_credentials; then
  print -rl -- "${westudy_cred_report[@]}" >>"$LOG"
else
  # 手で回したときにも理由が見えるように、ログと stderr の両方へ
  print -rl -- "${westudy_cred_report[@]}" | tee -a "$LOG" >&2
  write_state "$(date '+%Y-%m-%dT%H:%M:%S+09:00')" "$(date '+%Y-%m-%dT%H:%M:%S+09:00')" 2
  exit 2
fi

# 本体は HEADLESS を引数より優先する。認証の .env を読んだ後に決めて、残った値を引き継がない
export HEADLESS="$SHOW_HEADLESS"

STARTED="$(date '+%Y-%m-%dT%H:%M:%S+09:00')"
write_state "$STARTED" "" ""

# Mac 以外（テスト）には caffeinate が無い
KEEP_AWAKE=()
if [[ -x /usr/bin/caffeinate ]]; then
  # -u を付けない: 閉じた蓋の画面を約10秒だけ点け、消える時に
  # headless Chrome が終了信号を受けてログインの途中で切れる（2026-12-25）。-d も headless には不要
  KEEP_AWAKE=(/usr/bin/caffeinate -ims)
fi

set +e
{
  echo "# start $(date '+%Y-%m-%d %H:%M:%S %z')"
  echo "# out=$(mask_account "$OUT")"
  cd "$REPO_DIR"
  # 既存ファイルはスキップ。新規コメントの画像を拾うため --force
  "${KEEP_AWAKE[@]}" "$PY" -u "$SCRAPER" \
    --force --save-attachments --strict \
    --output-root "$OUT" \
    --state-dir "$STATE_DIR"
  # 取得の終了コードは echo の前に控える（{} の終了コードは echo の 0 になる）
  EC=$?
  echo "# end exit=${EC}"
} >>"$LOG" 2>&1
set -e
write_state "$STARTED" "$(date '+%Y-%m-%dT%H:%M:%S+09:00')" "$EC"
exit "$EC"
