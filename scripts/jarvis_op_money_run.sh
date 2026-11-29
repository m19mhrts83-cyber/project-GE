#!/bin/zsh
# お金を動かす鍵だけ、個人の 1Password（Touch ID）から渡して元のコマンドを動かす。
# 使い方: scripts/jarvis_op_money_run.sh python3 scripts/<元のスクリプト>.py [引数...]
# - 鍵の場所は config/op/money_personal.env（値は無い）。op run が実行中だけ環境変数に入れる。
# - サービスアカウントのトークンは外して個人アカウントで読む（＝人が Mac の前にいて Touch ID を通した時だけ動く）。
# - 通常の .env.jarvis_private は先に読み込む（他の設定用）。お金の鍵は .env 側の残りを消してから 1Password の値を使う。
# - 値は表示しない（op run は出力中の値を伏せる）。
set -uo pipefail
if [[ $# -eq 0 ]]; then
  echo "usage: $0 <command> [args...]" >&2
  exit 64
fi
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
OP="${OP_BIN:-/usr/local/bin/op}"
OP_ENV_FILE="${REPO_DIR}/config/op/money_personal.env"
[[ -x "$OP" ]] || { echo "op command is missing: $OP" >&2; exit 2; }
[[ -f "$OP_ENV_FILE" ]] || { echo "env file is missing: $OP_ENV_FILE" >&2; exit 2; }

PRIVATE_ENV="${HOME}/git-repos/.env.jarvis_private"
[[ -f "$PRIVATE_ENV" ]] || PRIVATE_ENV="${REPO_DIR}/.env.jarvis_private"
if [[ -f "$PRIVATE_ENV" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$PRIVATE_ENV"
  set +a
fi

# 1Password に移した鍵は .env 側の残りを使わない（読めなければ、はっきり失敗させる）
for k in $(grep -E '^[A-Z_][A-Z0-9_]*=' "$OP_ENV_FILE" | cut -d= -f1); do
  unset "$k"
done

cd "$REPO_DIR"
# 個人アカウントで読む。サービスアカウントのトークンは渡さない。
exec env -u OP_SERVICE_ACCOUNT_TOKEN -u OP_CONNECT_HOST -u OP_CONNECT_TOKEN \
  OP_ACCOUNT="${OP_ACCOUNT:-my.1password.com}" \
  "$OP" run --env-file="$OP_ENV_FILE" -- "$@"
