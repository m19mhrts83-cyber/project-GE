#!/bin/zsh
# 1Password（エージェント保管庫・Service Account jarvis-agents）の鍵を、実行中だけ環境変数で子へ渡す。
# 使い方: scripts/jarvis_op_agent_run.sh <参照ファイル config/op/*.env> <command> [args...]
#   例: scripts/jarvis_op_agent_run.sh config/op/slack_consult.env python3 scripts/jarvis_slack_webhook_post.py --channel consult ...
# - 先に .env.jarvis_private を読み（他の設定用）、参照ファイルにあるキーは .env 側の残りを消す（読めなければはっきり失敗）。
# - サービスアカウントのトークンはキーチェーン（既定 op-sa-jarvis-agents）から読み、op にだけ渡す。子には渡さない。
# - 鍵は起動引数に載せない（op run が環境変数として渡す）。値は表示しない。
# 終了コード: 子の終了コード／2=参照ファイル・引数が無い／3=トークンが読めない／127=op が無い
# 差し替え（相手の環境で変える所）: JARVIS_PRIVATE_ENV_FILE、OP_BIN、JARVIS_OP_KEYCHAIN_SERVICE、参照ファイルの保管庫ID
set -uo pipefail
NAME="jarvis_op_agent_run"
if (( $# < 2 )); then
  echo "usage: $0 <op-env-file> <command> [args...]" >&2
  exit 2
fi
OP_ENV_FILE="$1"; shift
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
[[ "$OP_ENV_FILE" = /* ]] || OP_ENV_FILE="${REPO_DIR}/${OP_ENV_FILE}"
if [[ ! -r "$OP_ENV_FILE" ]]; then
  echo "${NAME}: 1Password の参照ファイルが見つからない: ${OP_ENV_FILE}" >&2
  exit 2
fi
OP="${OP_BIN:-/usr/local/bin/op}"
[[ -x "$OP" ]] || { echo "${NAME}: op が無い: ${OP}" >&2; exit 127; }
SECURITY="${SECURITY_BIN:-/usr/bin/security}"
KEYCHAIN_SERVICE="${JARVIS_OP_KEYCHAIN_SERVICE:-op-sa-jarvis-agents}"

TOKEN="${OP_SERVICE_ACCOUNT_TOKEN:-}"
PRIVATE_ENV="${JARVIS_PRIVATE_ENV_FILE:-${HOME}/git-repos/.env.jarvis_private}"
[[ -f "$PRIVATE_ENV" ]] || PRIVATE_ENV="${REPO_DIR}/.env.jarvis_private"
if [[ -f "$PRIVATE_ENV" ]]; then
  set +u -a
  # shellcheck disable=SC1090
  source "$PRIVATE_ENV" >/dev/null 2>&1
  set +a -u
fi
unset OP_SERVICE_ACCOUNT_TOKEN
for k in $(grep -E '^[A-Z_][A-Z0-9_]*=' "$OP_ENV_FILE" | cut -d= -f1); do
  unset "$k"
done

if [[ -z "$TOKEN" ]]; then
  TOKEN="$("$SECURITY" find-generic-password -a "${USER:-$(id -un)}" -s "$KEYCHAIN_SERVICE" -w 2>/dev/null)"
fi
if [[ -z "$TOKEN" ]]; then
  echo "${NAME}: サービスアカウントのトークンをキーチェーンから読めない（サービス名 ${KEYCHAIN_SERVICE}）" >&2
  exit 3
fi
export JARVIS_OP_AGENT_RUN=1
OP_SERVICE_ACCOUNT_TOKEN="$TOKEN" exec "$OP" run --env-file="$OP_ENV_FILE" -- \
  /usr/bin/env -u OP_SERVICE_ACCOUNT_TOKEN "$@"
