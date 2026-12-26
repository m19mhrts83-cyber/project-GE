#!/bin/zsh
# 依頼デッキ（アイテム492）: Orca のアイテム＋動いている物件 → ~/.jarvis_state/request_deck/deck.json の launchd ランナー
# （5分おき・AI なし・読むだけ）。
#
# 何をする: scripts/request_deck_export.py を1回呼ぶ（既定は引数なし＝書き出す）。
#   読む先・区分の振り分け・終了コードの意味は Python 側の先頭コメントが正本。
#   標準出力には件数だけ（物件名・金額・題は deck.json にだけ書く）。
# 画面: 使わない。Orca の bot-items.sqlite を読み取り専用で開き、orca CLI（orca bot list --json）と
#   Supabase の REST を読むだけ。Selenium・画面操作・ロック解除は無い（Python の既定が selenium_env の
#   venv なのは、Jarvis 共通の Python をそこに置いているからで、Selenium は呼ばない）。
#   Mac のログイン中セッションなら画面ロック中でも動く。
# 秘密: Supabase の URL と鍵を秘密の .env（二層の「共通」側＝リポ直下の .env.jarvis_private）から
#   環境変数として読む。値も読込時の出力もログに出さない。.env が無くても止まらない
#   （Python 側が物件を読めず、終了コード 2＝一部だけ になる）。
# 入力: Orca のアイテム・ボット名、Supabase の物件。出力: ~/.jarvis_state/request_deck/deck.json、標準出力に件数。
# いつ動く: 5分おき（launchd/install_request_deck_export_launchd.sh が作る plist
#   com.matsunoma.jarvis.request-deck-export から、引数なしで呼ばれる）。
# ログ: ~/Library/Logs/jarvis_request_deck/launchd.out.log / launchd.err.log
#
# 要る設定（どれも省略時は従来どおりの動き）:
#   REQUEST_DECK_DISABLE=1           何もせず "disabled" を出して 0 で終わる（環境変数で渡す。.env より先に見る）
#   REQUEST_DECK_ENV_FILE            秘密の .env。無ければ JARVIS_PRIVATE_ENV_FILE、
#                                    それも無ければ <リポ>/.env.jarvis_private。無くても止まらない
#   REQUEST_DECK_PYTHON              使う Python。無ければ JARVIS_PYTHON（従来の名前）、
#                                    それも無ければ $HOME/selenium_env/venv/bin/python。
#                                    そこに実行できる Python が無ければ PATH の python3（従来どおり）。.env 側に書いても効く
#   ORCA_CLI_BIN_DIR                 orca コマンドのある場所（既定: /Applications/Orca.app/Contents/Resources/bin）
#   REQUEST_DECK_RUNNER_DRY_RUN=1    Python を起動せず、呼ぶコマンドだけ表示して 0 で終わる
#   見本: config/request_deck_export_runner.example.env
#
# 引数: 渡すとそのまま Python へ渡す（launchd は引数なし＝従来どおり書き出す）。
#   --dry-run（書かずに件数だけ）・--no-deals（物件を読まない）。
#   --push（書き出した後、アイテムの分だけを KPI のキー盤へ写す。Supabase の sync_meta の1行を上書き）。
#
# 手で動かす:
#   REQUEST_DECK_RUNNER_DRY_RUN=1 launchd/request_deck_export_runner.sh   # 設定の確かめだけ（何も呼ばない）
#   launchd/request_deck_export_runner.sh --dry-run                       # 読むだけ（deck.json に書かない）
#   launchd/request_deck_export_runner.sh                                 # 本番と同じ（書き出す）
# テスト: scripts/tests/test_request_deck_export_runner.py
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"
[[ "${REQUEST_DECK_DISABLE:-0}" == "1" ]] && { echo "disabled"; exit 0; }

ENV_FILE="${REQUEST_DECK_ENV_FILE:-${JARVIS_PRIVATE_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}}"
ENV_STATE="無し（読まずに続ける）"
if [[ -f "$ENV_FILE" ]]; then
  emulate -R sh -c "set -a; . '${ENV_FILE}'; set +a" >/dev/null 2>&1 || true
  ENV_STATE="読込済み・値は出さない"
fi

# orca（ボット名を読む）は Orca.app の中にある（launchd の PATH には入らない）
ORCA_BIN="${ORCA_CLI_BIN_DIR:-/Applications/Orca.app/Contents/Resources/bin}"
export PATH="${ORCA_BIN}:${HOME}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"

die() { echo "request_deck_export_runner: $*" >&2; exit 1; }

PY="${REQUEST_DECK_PYTHON:-${JARVIS_PYTHON:-${HOME}/selenium_env/venv/bin/python}}"
[[ -x "$PY" ]] || PY="$(command -v python3 || true)"
SCRIPT="${REPO_DIR}/scripts/request_deck_export.py"
CMD=("${PY:-python3}" "$SCRIPT" "$@")

if [[ "${REQUEST_DECK_RUNNER_DRY_RUN:-}" == "1" ]]; then
  echo "request_deck_export_runner: dry-run（Python は起動しない）"
  echo "  env: ${ENV_FILE}（${ENV_STATE}）"
  echo "  orca: ${ORCA_BIN}（$(command -v orca >/dev/null 2>&1 && echo 見つかった || echo 見つからない)）"
  echo "  cmd: ${CMD[*]}"
  exit 0
fi

[[ -n "$PY" ]] || die "Python が見つからない（REQUEST_DECK_PYTHON か JARVIS_PYTHON で指定）"

echo "# $(date '+%Y-%m-%d %H:%M:%S')"
# 0=全部読めた 2=一部だけ（前回の値も無い）1=書き出し失敗
exec "${CMD[@]}"
