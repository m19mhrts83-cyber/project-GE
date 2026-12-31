#!/bin/zsh
# comm_hub_backup_runner.sh の 1Password 版。コミュニケーション台帳（comm hub）の機械の予備を動かす。
#
# 何をする: 鍵を 1Password から読んで scripts/jarvis_comm_hub_backup.py を1回動かし、結果をログに残す。
#   元の runner との違いは鍵の読み方だけ。何を代走するかの判断は Python 側の先頭コメントが正本。
#   ★引数なしの実行は本番（台帳へ書き、必要なら Slack に出る）。確かめるだけなら --check か --dry-run。
# いつ動く: launchd の com.matsunoma.jarvis.comm-hub-backup（毎日 13:40 と 21:10）から引数なしで。
#   install_comm_hub_backup_launchd.sh が作る plist は元の runner を呼ぶ。こちらを使う Mac では
#   ProgramArguments をこのファイルに変えてある（インストーラを流し直すと元の runner に戻る）。
# 画面: 使わない（台帳・Slack・1Password は API だけ）。Selenium もブラウザも起動しない。
#   既定の Python が selenium_env にあるのは Jarvis 共通の置き場だから。
#   1Password はサービスアカウントで読むので、アプリの起動も Touch ID も要らない。
#   画面と関わるのはキーチェーンだけ: ログインキーチェーンが閉じている（再起動後の未ログイン・SSH など）と
#   トークンを読めず 3 で止まる。その環境では OP_SERVICE_ACCOUNT_TOKEN を環境変数で渡せば読みに行かない。
#
# 秘密の読み方（値も、.env 読込時のエラー文も出さない）:
#   1. 秘密の .env を source（1Password に移していない設定用）
#   2. 参照ファイル（KEY=op://保管庫/項目/フィールド。場所だけで値は無い）にあるキーは .env 側を捨てる。
#      1Password から読めないとき、古い .env の値で動き続けずに失敗させるため
#   3. サービスアカウントのトークンをキーチェーンから読み、op run が実行中だけ鍵を子へ渡す。
#      登録（本人がターミナルで。値は聞かれてから貼る）:
#        security add-generic-password -a "$USER" -s <サービス名> -w
#   使う鍵の名前: JARVIS_SUPABASE_URL・JARVIS_SUPABASE_SERVICE_ROLE_KEY（台帳）／
#     SLACK_WEBHOOK_AI_TEAM_HUB・SLACK_WEBHOOK_AI_TEAM_OPS（知らせ）
#
# 要る設定（どれも省略可。見本: config/comm_hub_backup_runner_op.example.env）:
#   元の runner と共通: JARVIS_PRIVATE_ENV_FILE・JARVIS_PYTHON_MAC・JARVIS_COMM_HUB_BACKUP_LOG_DIR
#   JARVIS_COMM_HUB_BACKUP_OP_ENV_FILE       参照ファイル（既定: <リポ>/config/op/comm_hub_backup.env）
#   JARVIS_COMM_HUB_BACKUP_KEYCHAIN_SERVICE  トークンのキーチェーンのサービス名（既定: op-sa-jarvis-agents）
#   OP_BIN                                   op コマンド（既定: /usr/local/bin/op）
#   SECURITY_BIN                             キーチェーンを読むコマンド（既定: /usr/bin/security。テスト用）
#
# 使い方:
#   launchd/comm_hub_backup_runner_op.sh --check     # 設定の確かめだけ（通信・書き込み・ログなし）。足りなければ 1
#   launchd/comm_hub_backup_runner_op.sh --dry-run   # 1Password と台帳を読み、判断だけ画面に出す（書き込み・投稿・ログなし）
#   launchd/comm_hub_backup_runner_op.sh             # 本番と同じ
# 失敗時: 終了コードは op run（＝Python）のものをそのまま返す（ログ末尾の「# end exit=N」と同じ）。
#   2＝秘密の .env か参照ファイルが無い・知らない引数、3＝トークンが読めない（どちらも何も動かさない）。
#   次の定時にまた動くので、1回の失敗は放っておいてよい。続くなら plist を元の runner に戻せる。
# テスト: scripts/tests/test_comm_hub_backup_runner_op.py
set -uo pipefail
NAME="comm_hub_backup_runner_op"
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR" || exit 1
SCRIPT="${REPO_DIR}/scripts/jarvis_comm_hub_backup.py"

MODE=run
if (( $# > 1 )); then
  echo "${NAME}: 引数は1つだけ（--check か --dry-run）" >&2
  exit 2
fi
case "${1:-}" in
  "") ;;
  --check) MODE=check ;;
  --dry-run) MODE=dry-run ;;
  *) echo "${NAME}: 知らない引数: $1（使えるのは --check と --dry-run）" >&2; exit 2 ;;
esac

# 呼び出し側が渡したトークンだけを使う（.env に同じ名前があっても使わない）
TOKEN="${OP_SERVICE_ACCOUNT_TOKEN:-}"

PRIVATE_ENV="${JARVIS_PRIVATE_ENV_FILE:-}"
if [[ -z "$PRIVATE_ENV" ]]; then
  PRIVATE_ENV="${HOME}/git-repos/.env.jarvis_private"
  [[ -f "$PRIVATE_ENV" ]] || PRIVATE_ENV="${REPO_DIR}/.env.jarvis_private"
fi
if [[ ! -f "$PRIVATE_ENV" ]]; then
  echo "${NAME}: 秘密の .env が見つからない: ${PRIVATE_ENV}" >&2
  exit 2
fi
# zsh のエラー文には値の切れ端が混ざるので、文は出さず「読めない行がある」とだけ残す
ENV_STATE="読込済み"
set +u
[[ -z "$( (source "$PRIVATE_ENV") 2>&1 >/dev/null )" ]] || ENV_STATE="読めない行がある（引用符を確認）"
set -a
# shellcheck disable=SC1090
source "$PRIVATE_ENV" >/dev/null 2>&1
set +a
set -u
unset OP_SERVICE_ACCOUNT_TOKEN

PY="${JARVIS_PYTHON_MAC:-${HOME}/selenium_env/venv/bin/python}"
LOG_DIR="${JARVIS_COMM_HUB_BACKUP_LOG_DIR:-${HOME}/Library/Logs/jarvis_comm_hub_backup}"
OP="${OP_BIN:-/usr/local/bin/op}"
SECURITY="${SECURITY_BIN:-/usr/bin/security}"
OP_ENV_FILE="${JARVIS_COMM_HUB_BACKUP_OP_ENV_FILE:-${REPO_DIR}/config/op/comm_hub_backup.env}"
KEYCHAIN_SERVICE="${JARVIS_COMM_HUB_BACKUP_KEYCHAIN_SERVICE:-op-sa-jarvis-agents}"
KEYCHAIN_ACCOUNT="${USER:-$(id -un)}"

if [[ ! -r "$OP_ENV_FILE" ]]; then
  echo "${NAME}: 1Password の参照ファイルが見つからない: ${OP_ENV_FILE}" >&2
  exit 2
fi
OP_LINES=("${(@f)$(grep -E '^[A-Z_][A-Z0-9_]*=' "$OP_ENV_FILE")}")
OP_LINES=(${OP_LINES:#})
for line in "${OP_LINES[@]}"; do
  unset "${line%%=*}"
done

if [[ "$MODE" == check ]]; then
  ng=0
  report() { # report <0なら OK> <文>
    if (( $1 == 0 )); then echo "- OK $2"; else echo "- NG $2"; ng=1; fi
  }
  echo "${NAME}: --check（通信・書き込み・投稿はしない）"
  [[ "$ENV_STATE" == "読込済み" ]]; report $? "秘密の .env: ${PRIVATE_ENV}（${ENV_STATE}・値は出さない）"
  echo "- OK ログ: ${LOG_DIR}"
  [[ -x "$OP" ]]; report $? "op コマンド: ${OP}（OP_BIN で指定）"
  if [[ -n "$TOKEN" ]]; then
    report 0 "トークン: 環境変数 OP_SERVICE_ACCOUNT_TOKEN"
  else
    # -w を付けないので、項目の有無だけで値は読まない
    "$SECURITY" find-generic-password -a "$KEYCHAIN_ACCOUNT" -s "$KEYCHAIN_SERVICE" >/dev/null 2>&1
    report $? "トークン: キーチェーンの項目 ${KEYCHAIN_SERVICE}（有無だけ）"
  fi
  (( ${#OP_LINES} > 0 )); report $? "参照ファイル: ${OP_ENV_FILE}（${#OP_LINES} 件）"
  for line in "${OP_LINES[@]}"; do
    # 本体の --check には値の代わりに参照（op://…）を渡し、「どこから読むか決まっている」ことだけを見る
    if [[ "${line#*=}" == op://?*/?*/?* ]]; then
      export "$line"
    else
      report 1 "参照ファイルの ${line%%=*} が op://保管庫/項目/フィールド の形でない"
    fi
  done
  if [[ -x "$PY" ]]; then
    echo "- OK Python: ${PY}"
    "$PY" "$SCRIPT" --check || ng=1
  else
    report 1 "Python が無い: ${PY}（JARVIS_PYTHON_MAC で指定）"
  fi
  echo "  （1Password の鍵は参照の有無だけ。実際に読めるかは --dry-run で確かめる）"
  exit $ng
fi

if [[ -z "$TOKEN" ]]; then
  TOKEN="$("$SECURITY" find-generic-password -a "$KEYCHAIN_ACCOUNT" -s "$KEYCHAIN_SERVICE" -w 2>/dev/null)"
fi
if [[ -z "$TOKEN" ]]; then
  echo "${NAME}: サービスアカウントのトークンをキーチェーンから読めない（サービス名 ${KEYCHAIN_SERVICE}）" >&2
  exit 3
fi

# トークンは op にだけ渡す（Python には渡さない）
run_backup() {
  OP_SERVICE_ACCOUNT_TOKEN="$TOKEN" "$OP" run --env-file="$OP_ENV_FILE" -- \
    /usr/bin/env -u OP_SERVICE_ACCOUNT_TOKEN "$PY" "$SCRIPT" "$@"
}

if [[ "$MODE" == dry-run ]]; then
  run_backup --dry-run
  exit $?
fi

mkdir -p "$LOG_DIR"
find "$LOG_DIR" -maxdepth 1 -name 'backup_*.log' -mtime +30 -delete 2>/dev/null || true
LOG="${LOG_DIR}/backup_$(date +%Y%m%d_%H%M%S).log"
{
  echo "# start $(date '+%Y-%m-%d %H:%M:%S %z') via=1password"
  [[ "$ENV_STATE" == "読込済み" ]] || echo "# env: ${ENV_STATE}"
  run_backup
  RC=$?
  echo "# end exit=${RC}"
} >>"$LOG" 2>&1
exit "${RC:-1}"
