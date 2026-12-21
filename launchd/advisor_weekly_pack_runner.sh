#!/bin/zsh
# 顧問週次材料パックを Drive outbox に書く launchd ランナー（コーチング部 19:00 前）。
#
# 何をする: scripts/jarvis_advisor_weekly_pack.py --apply を動かす
#   （会議ノート要約・パートナー差分・git・Journal ギャップを1本の md にまとめ、outbox に置く）。
#   送信はしない。ブラウザ（Selenium など）も使わない（HTTP と手元ファイルだけ。画面なしで動く）。
# いつ動く: 日曜 18:40 JST（launchd/install_advisor_weekly_pack_launchd.sh が作る plist から、引数なしで呼ばれる）。
#
# 要る設定（どれも省略時は従来どおりの動き）:
#   JARVIS_PRIVATE_ENV_FILE      秘密の .env（既定: <リポ>/.env.jarvis_private）。無ければ止まる（終了コード 1）
#                                中の GSK_API_KEY などを環境変数として Python に渡す。値はログに出さない
#   ADVISOR_WEEKLY_PACK_PYTHON   使う Python（既定: $HOME/selenium_env/venv/bin/python）。.env 側に書いても効く
#   ADVISOR_WEEKLY_PACK_RUNNER_DRY_RUN=1
#                                Python を起動せず、使う Python・.env の場所・引数だけ表示して 0 で終わる
#   JARVIS_ADVISOR_WEEKLY_PACK_DISABLE=1   Python 側で何もせず終わる（従来からの止め方）
#   見本: config/advisor_weekly_pack_runner.example.env
#
# 引数: 無ければ --apply（launchd と同じ）。付ければそのまま Python に渡す（--apply は付けない）。
#
# 手で動かす:
#   ADVISOR_WEEKLY_PACK_RUNNER_DRY_RUN=1 launchd/advisor_weekly_pack_runner.sh   # 設定の確かめだけ
#   launchd/advisor_weekly_pack_runner.sh --dry-run                              # outbox に書かず本文を表示
#   launchd/advisor_weekly_pack_runner.sh                                        # 本番と同じ（outbox に書く）
# テスト: scripts/tests/test_advisor_weekly_pack_runner.py
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

ENV_FILE="${JARVIS_PRIVATE_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}"
if [[ ! -f "$ENV_FILE" ]]; then
  echo "advisor_weekly_pack_runner: 秘密の .env が見つからない: ${ENV_FILE}" >&2
  exit 1
fi
set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

PYTHON_BIN="${ADVISOR_WEEKLY_PACK_PYTHON:-${HOME}/selenium_env/venv/bin/python}"
SCRIPT="${REPO_DIR}/scripts/jarvis_advisor_weekly_pack.py"
if (( $# == 0 )); then
  set -- --apply
fi

if [[ "${ADVISOR_WEEKLY_PACK_RUNNER_DRY_RUN:-}" == "1" ]]; then
  echo "advisor_weekly_pack_runner: dry-run（Python は起動しない）"
  echo "  python: ${PYTHON_BIN}"
  echo "  env:    ${ENV_FILE}（読込済み・値は出さない）"
  echo "  script: ${SCRIPT}"
  echo "  args:   $*"
  exit 0
fi

if [[ ! -x "$PYTHON_BIN" ]]; then
  echo "advisor_weekly_pack_runner: Python が実行できない: ${PYTHON_BIN}（ADVISOR_WEEKLY_PACK_PYTHON で指定）" >&2
  exit 1
fi
exec "$PYTHON_BIN" "$SCRIPT" "$@"
