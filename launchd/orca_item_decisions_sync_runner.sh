#!/bin/zsh
# Orca アイテムの「オーナーの答え」→ 判断ログ owner_decisions（30分おき・AI なし・足すだけ）の launchd ランナー。
#
# 何をする: scripts/jarvis_orca_item_decisions_sync.py を1回呼ぶ（既定の引数は --apply＝新しい答えだけ足す）。
#   拾い方・二重防止（idem_key）・状態ファイルは Python 側の先頭コメントが正本。既存行は変えない。
# 画面: 使わない。Orca の CLI（orca bot item list/show --json）を読むだけで、Selenium・画面操作・
#   ロック解除は無い。Orca アプリが起動している Mac のログイン中セッションなら画面ロック中でも動く。
# 秘密: Supabase の URL と鍵（JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY）を秘密の .env
#   （二層の「共通」側＝リポ直下の .env.jarvis_private）から環境変数として読む。1Password（op）は使わない。
#   値も読込時の出力もログに出さない。.env が無くても止まらない（Python 側が鍵なしで失敗を出す）。
# 入力: Orca のアイテム活動（orca CLI）。出力: owner_decisions への追加、
#   状態 ~/.local/share/jarvis/orca-item-decisions/state.json（最後に見た時刻だけ）、標準出力に件数。
# いつ動く: 30分おき（launchd/install_orca_item_decisions_sync_launchd.sh が作る plist
#   com.matsunoma.jarvis.orca-item-decisions-sync から、引数なしで呼ばれる）。
# ログ: ~/Library/Logs/jarvis_orca_item_decisions/launchd.out.log / launchd.err.log
#
# 要る設定（どれも省略時は従来どおりの動き）:
#   ORCA_ITEM_DECISIONS_DISABLE=1          何もせず "disabled" を出して 0 で終わる（環境変数で渡す。.env より先に見る）
#   JARVIS_PRIVATE_ENV_FILE                秘密の .env（既定: <リポ>/.env.jarvis_private）。無くても止まらない
#   ORCA_ITEM_DECISIONS_PYTHON             使う Python。無ければ JARVIS_PYTHON（従来の名前）、
#                                          それも無ければ $HOME/selenium_env/venv/bin/python。.env 側に書いても効く
#   ORCA_CLI_BIN_DIR                       orca コマンドのある場所（既定: /Applications/Orca.app/Contents/Resources/bin）
#   ORCA_ITEM_DECISIONS_RUNNER_DRY_RUN=1   Python を起動せず、呼ぶコマンドだけ表示して 0 で終わる
#   見本: config/orca_item_decisions_sync_runner.example.env
#
# 引数: 渡すと既定の --apply の代わりにそれを Python へ渡す（launchd は引数なし＝従来どおり --apply）。
#   Python 側は --apply が無ければ dry-run（読むだけ）なので、--show 10 などを渡すと書かずに確かめられる。
#
# 手で動かす:
#   ORCA_ITEM_DECISIONS_RUNNER_DRY_RUN=1 launchd/orca_item_decisions_sync_runner.sh   # 設定の確かめだけ（何も呼ばない）
#   launchd/orca_item_decisions_sync_runner.sh --show 10                              # 読むだけ（owner_decisions に書かない）
#   launchd/orca_item_decisions_sync_runner.sh                                        # 本番と同じ（--apply）
# テスト: scripts/tests/test_orca_item_decisions_sync_runner.py
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"
[[ "${ORCA_ITEM_DECISIONS_DISABLE:-0}" == "1" ]] && { echo "disabled"; exit 0; }

ENV_FILE="${JARVIS_PRIVATE_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}"
ENV_STATE="無し（読まずに続ける）"
if [[ -f "$ENV_FILE" ]]; then
  emulate -R sh -c "set -a; . '${ENV_FILE}'; set +a" >/dev/null 2>&1 || true
  ENV_STATE="読込済み・値は出さない"
fi

ORCA_BIN="${ORCA_CLI_BIN_DIR:-/Applications/Orca.app/Contents/Resources/bin}"
export PATH="${ORCA_BIN}:${HOME}/.local/bin:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin"

die() { echo "orca_item_decisions_sync_runner: $*" >&2; exit 1; }

PY="${ORCA_ITEM_DECISIONS_PYTHON:-${JARVIS_PYTHON:-${HOME}/selenium_env/venv/bin/python}}"
SCRIPT="${REPO_DIR}/scripts/jarvis_orca_item_decisions_sync.py"
if (( $# )); then ARGS=("$@"); else ARGS=(--apply); fi
CMD=("$PY" "$SCRIPT" "${ARGS[@]}")

if [[ "${ORCA_ITEM_DECISIONS_RUNNER_DRY_RUN:-}" == "1" ]]; then
  echo "orca_item_decisions_sync_runner: dry-run（Python は起動しない）"
  echo "  env: ${ENV_FILE}（${ENV_STATE}）"
  echo "  orca: ${ORCA_BIN}（$(command -v orca >/dev/null 2>&1 && echo 見つかった || echo 見つからない)）"
  echo "  cmd: ${CMD[*]}"
  exit 0
fi

command -v "$PY" >/dev/null 2>&1 || die "Python が見つからない: ${PY}（ORCA_ITEM_DECISIONS_PYTHON か JARVIS_PYTHON で指定）"

echo "# $(date '+%Y-%m-%d %H:%M:%S')"
exec "${CMD[@]}"
