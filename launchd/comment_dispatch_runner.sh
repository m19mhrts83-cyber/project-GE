#!/bin/zsh
# 317 コメント起動 — Mac 本線の launchd ランナー（300秒ごと）。
#
# 何をする: scripts/jarvis_comment_dispatch.py を1回呼ぶ（既定の引数は --apply）。
#   Python 側が Slack FB スレと Todoist Webhook の受け箱を見て、Ack・分類・任意の L2 を行う。
#   停止・夜間除外（JST 0〜6時）・冗長の止め方は Python 側の環境変数（JARVIS_COMMENT_DISPATCH_*）。
#   中身は Slack Webhook・Todoist・Supabase の API を読み書きするだけで、ブラウザ（Selenium など）・
#   画面・ロック解除は使わない＝画面なし（ログイン後のバックグラウンド）で動く。
# 入力: 秘密の .env（Slack・Todoist・Supabase の鍵。Python 側が環境変数として読む）。
# 出力: Python 側の記録（.jarvis_state/comment_dispatch.json・heartbeat・Slack）。
# いつ動く: 300秒ごと（launchd/install_comment_dispatch_launchd.sh が作る plist
#   com.matsunoma.jarvis.comment-dispatch から、引数なしで呼ばれる）。
# ログ: ~/Library/Logs/jarvis_comment_dispatch/launchd.out.log / launchd.err.log
# 正本: docs/AIエージェントチーム/44_コメント常駐起動_317_20261022.md
#
# 要る設定（どれも省略時は従来どおりの動き）:
#   JARVIS_PRIVATE_ENV_FILE           秘密の .env（既定: <リポ>/.env.jarvis_private）。無くても止まらない
#                                     値も読込時の出力もログに出さない
#   COMMENT_DISPATCH_PYTHON           使う Python。無ければ JARVIS_PYTHON（従来の名前）、
#                                     それも無ければ $HOME/selenium_env/venv/bin/python。.env 側に書いても効く
#   COMMENT_DISPATCH_RUNNER_DRY_RUN=1 Python を起動せず、呼ぶコマンドだけ表示して 0 で終わる
#   見本: config/comment_dispatch_runner.example.env
#
# 引数: 渡した引数はそのまま Python へ（無ければ --apply＝従来どおり）。
#
# 手で動かす:
#   COMMENT_DISPATCH_RUNNER_DRY_RUN=1 launchd/comment_dispatch_runner.sh   # 設定の確かめだけ（何も呼ばない）
#   launchd/comment_dispatch_runner.sh                                      # 本番と同じ（--apply）
# テスト: scripts/tests/test_comment_dispatch_runner.py
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

ENV_FILE="${JARVIS_PRIVATE_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}"
ENV_STATE="無し（読まずに続ける）"
if [[ -f "$ENV_FILE" ]]; then
  emulate -R sh -c "set -a; . '${ENV_FILE}'; set +a" >/dev/null 2>&1 || true
  ENV_STATE="読込済み・値は出さない"
fi

die() { echo "comment_dispatch_runner: $*" >&2; exit 1; }

PY="${COMMENT_DISPATCH_PYTHON:-${JARVIS_PYTHON:-${HOME}/selenium_env/venv/bin/python}}"
SCRIPT="${REPO_DIR}/scripts/jarvis_comment_dispatch.py"
(( $# > 0 )) && ARGS=("$@") || ARGS=(--apply)
CMD=("$PY" "$SCRIPT" "${ARGS[@]}")

if [[ "${COMMENT_DISPATCH_RUNNER_DRY_RUN:-}" == "1" ]]; then
  echo "comment_dispatch_runner: dry-run（Python は起動しない）"
  echo "  env: ${ENV_FILE}（${ENV_STATE}）"
  echo "  cmd: ${CMD[*]}"
  exit 0
fi

command -v "$PY" >/dev/null 2>&1 || die "Python が見つからない: ${PY}（COMMENT_DISPATCH_PYTHON か JARVIS_PYTHON で指定）"

exec "${CMD[@]}"
