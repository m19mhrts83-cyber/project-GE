#!/bin/zsh
# コミュニケーション台帳（comm hub）の機械の予備。GHA が止まったときだけ代走する launchd ランナー。
#
# 何をする: scripts/jarvis_comm_hub_backup.py を1回動かし、結果をログに残す。
#   ボットの受付の本登録（毎回）／未返信のつなぎ直し・突き合わせ・止まりの知らせ（古い時だけ）。
#   何を代走するかの判断は Python 側の先頭コメントが正本。
#   ★引数なしの実行は本番（台帳へ書き、必要なら Slack に出る）。確かめるだけなら --check か --dry-run。
# いつ動く: 毎日 13:40 と 21:10（launchd/install_comm_hub_backup_launchd.sh が作る plist
#   com.matsunoma.jarvis.comm-hub-backup から、引数なしで呼ばれる）。
#   1Password 版の comm_hub_backup_runner_op.sh に差し替えて動かしている Mac では、こちらは戻し用の控え。
#   どちらが動くかは plist の ProgramArguments で見る。インストーラを流し直すとこちらに戻る。
# 画面: 使わない（台帳と Slack は API だけ）。Selenium もブラウザも起動しない。
#   既定の Python が selenium_env にあるのは Jarvis 共通の置き場だから。
#
# 入力: 秘密の .env と、台帳の heartbeat（sync_meta の job_ok:*）・受付の表（comm_intake）。
# 出力: 台帳への書き込み、Slack（#ai-hub・#ops）、ログ backup_<日時>.log（30日で消す）。
#
# 要る設定（どれも省略時は従来どおり。見本: config/comm_hub_backup_runner.example.env）:
#   JARVIS_PRIVATE_ENV_FILE       秘密の .env（既定: $HOME/git-repos/.env.jarvis_private、
#                                 無ければ <リポ>/.env.jarvis_private）
#   JARVIS_PYTHON_MAC             使う Python（既定: $HOME/selenium_env/venv/bin/python）。.env に書いても効く
#   JARVIS_COMM_HUB_BACKUP_LOG_DIR  ログの置き場（既定: $HOME/Library/Logs/jarvis_comm_hub_backup）。.env でも可
# 秘密の読み方: .env を source して環境変数で子へ渡す。値も、読込時のエラー文もログに出さない。使う名前:
#   JARVIS_SUPABASE_URL・JARVIS_SUPABASE_SERVICE_ROLE_KEY（台帳）／
#   SLACK_WEBHOOK_AI_TEAM_HUB・SLACK_WEBHOOK_AI_TEAM_OPS（知らせ）
#
# 使い方:
#   launchd/comm_hub_backup_runner.sh --check     # 設定の確かめだけ（通信・書き込み・ログなし）。足りなければ 1
#   launchd/comm_hub_backup_runner.sh --dry-run   # 台帳を読んで判断だけ画面に出す（書き込み・投稿・ログなし）
#   launchd/comm_hub_backup_runner.sh             # 本番と同じ
# 失敗時: 終了コードは Python のものをそのまま返す（ログ末尾の「# end exit=N」と同じ）。
#   秘密の .env が無い・知らない引数は 2（何も動かさない）。次の定時にまた動くので、1回の失敗は放っておいてよい。
# テスト: scripts/tests/test_comm_hub_backup_runner.py
set -uo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR" || exit 1
SCRIPT="${REPO_DIR}/scripts/jarvis_comm_hub_backup.py"

MODE=run
if (( $# > 1 )); then
  echo "comm_hub_backup_runner: 引数は1つだけ（--check か --dry-run）" >&2
  exit 2
fi
case "${1:-}" in
  "") ;;
  --check) MODE=check ;;
  --dry-run) MODE=dry-run ;;
  *) echo "comm_hub_backup_runner: 知らない引数: $1（使えるのは --check と --dry-run）" >&2; exit 2 ;;
esac

PRIVATE_ENV="${JARVIS_PRIVATE_ENV_FILE:-}"
if [[ -z "$PRIVATE_ENV" ]]; then
  PRIVATE_ENV="${HOME}/git-repos/.env.jarvis_private"
  [[ -f "$PRIVATE_ENV" ]] || PRIVATE_ENV="${REPO_DIR}/.env.jarvis_private"
fi
if [[ ! -f "$PRIVATE_ENV" ]]; then
  echo "comm_hub_backup_runner: 秘密の .env が見つからない: ${PRIVATE_ENV}" >&2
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

PY="${JARVIS_PYTHON_MAC:-${HOME}/selenium_env/venv/bin/python}"
LOG_DIR="${JARVIS_COMM_HUB_BACKUP_LOG_DIR:-${HOME}/Library/Logs/jarvis_comm_hub_backup}"

if [[ "$MODE" == check ]]; then
  ng=0
  echo "comm_hub_backup_runner: --check（通信・書き込み・投稿はしない）"
  if [[ "$ENV_STATE" == "読込済み" ]]; then mark=OK; else mark=NG; ng=1; fi
  echo "- ${mark} 秘密の .env: ${PRIVATE_ENV}（${ENV_STATE}・値は出さない）"
  echo "- OK ログ: ${LOG_DIR}"
  if [[ -x "$PY" ]]; then
    echo "- OK Python: ${PY}"
    "$PY" "$SCRIPT" --check || ng=1
  else
    echo "- NG Python が無い: ${PY}（JARVIS_PYTHON_MAC で指定）"
    ng=1
  fi
  exit $ng
fi

if [[ "$MODE" == dry-run ]]; then
  "$PY" "$SCRIPT" --dry-run
  exit $?
fi

mkdir -p "$LOG_DIR"
find "$LOG_DIR" -maxdepth 1 -name 'backup_*.log' -mtime +30 -delete 2>/dev/null || true
LOG="${LOG_DIR}/backup_$(date +%Y%m%d_%H%M%S).log"
{
  echo "# start $(date '+%Y-%m-%d %H:%M:%S %z')"
  [[ "$ENV_STATE" == "読込済み" ]] || echo "# env: ${ENV_STATE}"
  "$PY" "$SCRIPT"
  RC=$?
  echo "# end exit=${RC}"
} >>"$LOG" 2>&1
exit "${RC:-1}"
