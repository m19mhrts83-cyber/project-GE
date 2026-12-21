#!/bin/zsh
# 台帳（comm hub）へメールを書き足す launchd ランナー（毎朝 5:45）。
#
# 何をする: scripts/jarvis_comm_hub.py を2回呼ぶ。
#   1) ingest-mail-triage --days <N> --apply   要確認メール（トリアージ結果）→ 台帳の inquiry
#   2) ingest-mail-sent --account <名>... --days <N> --apply   自分の送信メール → 台帳の self
#   どちらも失敗しても止めず「# comm hub soft-fail: …」と書いて次へ進む（従来どおり）。
#   メールの送信・Slack 投稿はしない。Gmail は API（トークン）で読むだけで、
#   ブラウザ（Selenium など）・画面・ロック解除は使わない＝画面なし（ログイン後のバックグラウンド）で動く。
# 入力: 秘密の .env（台帳の接続先など）と Gmail のトークン（Python 側が読む）。
# 出力: 台帳（comm hub）への書き足し。標準出力に「# start / # end」の時刻つきの記録。
# いつ動く: 毎朝 5:45（scripts/install_comm_hub_mail_launchd.sh が作る plist
#   com.matsunoma.jarvis.comm-hub-mail から、引数なしで呼ばれる）。
# ログ: ~/Library/Logs/comm_hub_mail/launchd.out.log / launchd.err.log
#
# 要る設定（どれも省略時は従来どおりの動き）:
#   JARVIS_COMM_HUB=0               止める（"disabled" と出して 0 で終わる。.env を読む前に見る）
#   JARVIS_PRIVATE_ENV_FILE         秘密の .env（既定: <リポ>/.env.jarvis_private）。無くても止まらない
#                                   値も読込時の出力もログに出さない
#   COMM_HUB_MAIL_PYTHON            使う Python。無ければ JARVIS_PYTHON（従来の名前）、
#                                   それも無ければ $HOME/selenium_env/venv/bin/python。.env 側に書いても効く
#   COMM_HUB_MAIL_SENT_ACCOUNTS     送信を読むアカウントの呼び名（空白区切り。既定: admin estate）
#                                   呼び名とトークンの対応は scripts/jarvis_comm_hub_mail.py 側
#   COMM_HUB_MAIL_TRIAGE_DAYS       要確認メールを遡る日数（既定: 14）
#   COMM_HUB_MAIL_SENT_DAYS         送信メールを遡る日数（既定: 3）
#   COMM_HUB_MAIL_RUNNER_DRY_RUN=1  Python を起動せず、呼ぶコマンドだけ表示して 0 で終わる
#   見本: config/comm_hub_mail_runner.example.env
#
# 設定がおかしい時（Python が無い・日数が数字でない・アカウントが空）は理由を出して 1 で止まる。
#
# 手で動かす:
#   COMM_HUB_MAIL_RUNNER_DRY_RUN=1 launchd/comm_hub_mail_runner.sh   # 設定の確かめだけ（台帳に触らない）
#   launchd/comm_hub_mail_runner.sh                                   # 本番と同じ（台帳に書き足す）
# テスト: scripts/tests/test_comm_hub_mail_runner.py
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"
echo "# start $(date '+%Y-%m-%d %H:%M:%S %z') repo=${REPO_DIR}"
[[ "${JARVIS_COMM_HUB:-1}" == "0" ]] && { echo "disabled"; exit 0; }
export PATH="$HOME/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"

ENV_FILE="${JARVIS_PRIVATE_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}"
ENV_STATE="無し（読まずに続ける）"
if [[ -f "$ENV_FILE" ]]; then
  emulate -R sh -c "set -a; . '${ENV_FILE}'; set +a" >/dev/null 2>&1 || true
  ENV_STATE="読込済み・値は出さない"
fi

die() { echo "comm_hub_mail_runner: $*" >&2; exit 1; }

PY="${COMM_HUB_MAIL_PYTHON:-${JARVIS_PYTHON:-${HOME}/selenium_env/venv/bin/python}}"
SCRIPT="${REPO_DIR}/scripts/jarvis_comm_hub.py"
TRIAGE_DAYS="${COMM_HUB_MAIL_TRIAGE_DAYS:-14}"
SENT_DAYS="${COMM_HUB_MAIL_SENT_DAYS:-3}"
ACCOUNTS=(${=${COMM_HUB_MAIL_SENT_ACCOUNTS:-admin estate}})

[[ "$TRIAGE_DAYS" == <-> ]] || die "COMM_HUB_MAIL_TRIAGE_DAYS は数字で（今: ${TRIAGE_DAYS}）"
[[ "$SENT_DAYS" == <-> ]] || die "COMM_HUB_MAIL_SENT_DAYS は数字で（今: ${SENT_DAYS}）"
(( ${#ACCOUNTS} > 0 )) || die "COMM_HUB_MAIL_SENT_ACCOUNTS が空。送信を読むアカウントの呼び名を空白区切りで"

ACCOUNT_ARGS=()
for a in "${ACCOUNTS[@]}"; do ACCOUNT_ARGS+=(--account "$a"); done
TRIAGE_CMD=("$PY" "$SCRIPT" ingest-mail-triage --days "$TRIAGE_DAYS" --apply)
SENT_CMD=("$PY" "$SCRIPT" ingest-mail-sent "${ACCOUNT_ARGS[@]}" --days "$SENT_DAYS" --apply)

if [[ "${COMM_HUB_MAIL_RUNNER_DRY_RUN:-}" == "1" ]]; then
  echo "comm_hub_mail_runner: dry-run（Python は起動しない）"
  echo "  env:    ${ENV_FILE}（${ENV_STATE}）"
  echo "  triage: ${TRIAGE_CMD[*]}"
  echo "  sent:   ${SENT_CMD[*]}"
  exit 0
fi

command -v "$PY" >/dev/null 2>&1 || die "Python が見つからない: ${PY}（COMM_HUB_MAIL_PYTHON か JARVIS_PYTHON で指定）"

"${TRIAGE_CMD[@]}" || echo "# comm hub soft-fail: ingest-triage"
"${SENT_CMD[@]}" || echo "# comm hub soft-fail: ingest-sent"
echo "# end $(date '+%Y-%m-%d %H:%M:%S %z')"
