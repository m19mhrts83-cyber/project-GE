#!/bin/zsh
# FRIDAY / Jarvis 共用: Todoist CLI を秘密をチャットに出さず実行する。
#
# 何をする: 秘密の .env から TODOIST_API_TOKEN を読み込み、scripts/jarvis_todoist_api.py に
#   引数をそのまま渡して1回呼ぶだけ（サブコマンドの中身は Python 側の先頭コメントが正本）。
#   終了コードは Python のまま。トークンの値は表示しない（無い時も「未設定」とだけ出す）。
# 画面: 使わない。Selenium も Chrome も呼ばず、Todoist の REST API を HTTP で叩くだけ
#   （ロック中・画面なし・SSH 越しでもそのまま動く）。Python の既定が selenium_env の venv なのは
#   Jarvis 共通の Python をそこに置いているからで、Selenium は呼ばない。
#
# 要る物: Python 3（標準ライブラリ＋PyYAML）、<リポ>/scripts/jarvis_todoist_api.py、秘密の .env。
#
# 設定（どれも省略時は従来どおりの動き）:
#   FRIDAY_TODOIST_ENV_FILE   秘密の .env の場所。無ければ JARVIS_PRIVATE_ENV_FILE、
#                             それも無ければ <リポ>/.env.jarvis_private（マスター・二層の上側）
#   FRIDAY_TODOIST_PYTHON     使う Python。無ければ JARVIS_PYTHON（従来の名前）、それも無ければ
#                             $HOME/selenium_env/venv/bin/python。そこに実行できる Python が無ければ PATH の python3
#   FRIDAY_TODOIST_DRY_RUN=1  Python を起動せず、使う .env の場所・Python・呼ぶコマンドと
#                             トークンの有無（set/unset だけ）を表示して 0 で終わる（Todoist に触れない）
#   .env の中で使う項目: TODOIST_API_TOKEN（必須・Jarvis 分身）。見本は .env.jarvis_private.example
#
# 秘密（.env 二層）: マスター .env.jarvis_private を読む。社員フォルダの .env から呼ぶ時は
#   FRIDAY_TODOIST_ENV_FILE でその .env を指せばよい。.env の値は source するだけで表示しない。
#
# 使い方（リポのどこからでも）:
#   FRIDAY_TODOIST_DRY_RUN=1 ./scripts/friday_todoist.sh whoami   # 設定の確かめだけ（何も呼ばない）
#   ./scripts/friday_todoist.sh whoami
#   ./scripts/friday_todoist.sh lane --id apps
#   ./scripts/friday_todoist.sh update-status --task-id … --lane apps --status オーナー確認
#   ./scripts/friday_todoist.sh comment --task-id … --text 'サマリ: …'
#   ./scripts/friday_todoist.sh complete-task --lane apps --task-id … \
#     --comment 'タスク完了したよ（FRIDAY・オーナー確認OK）'
#
# 方針:
# - FRIDAY は .env を cat／チャット貼付しない（このラッパー経由のみ）
# - 完了は必ずオーナー確認 → オーナー了承後（jarvis-todoist-owner-confirm.mdc）
# テスト: scripts/tests/test_friday_todoist_sh.py
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO"

ENV_FILE="${FRIDAY_TODOIST_ENV_FILE:-${JARVIS_PRIVATE_ENV_FILE:-$REPO/.env.jarvis_private}}"
PY="${FRIDAY_TODOIST_PYTHON:-${JARVIS_PYTHON:-${HOME}/selenium_env/venv/bin/python}}"
[[ -x "$PY" ]] || PY="$(command -v python3 || true)"
CLI="$REPO/scripts/jarvis_todoist_api.py"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "[friday-todoist][ERROR] missing $ENV_FILE" >&2
  exit 2
fi
if [[ -z "$PY" ]]; then
  echo "[friday-todoist][ERROR] python not found（FRIDAY_TODOIST_PYTHON か JARVIS_PYTHON で指定）" >&2
  exit 2
fi
if [[ ! -f "$CLI" ]]; then
  echo "[friday-todoist][ERROR] missing $CLI" >&2
  exit 2
fi

set -a
# shellcheck disable=SC1090
source "$ENV_FILE" >/dev/null
set +a

if [[ "${FRIDAY_TODOIST_DRY_RUN:-}" == "1" ]]; then
  echo "[friday-todoist] dry-run（Python は起動しない・Todoist に触れない）"
  echo "  repo: ${REPO}"
  echo "  env_file: ${ENV_FILE}"
  echo "  token: $([[ -n "${TODOIST_API_TOKEN:-}" ]] && echo set || echo unset)"
  echo "  python: ${PY}"
  echo "  run: $PY $CLI${*:+ $*}"
  exit 0
fi

if [[ -z "${TODOIST_API_TOKEN:-}" ]]; then
  echo "[friday-todoist][ERROR] TODOIST_API_TOKEN unset in $(basename "$ENV_FILE")" >&2
  exit 2
fi

exec "$PY" "$CLI" "$@"
