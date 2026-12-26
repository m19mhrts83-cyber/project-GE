#!/bin/zsh
# AIエージェントチーム — Drive「★AIエージェントチーム」へ文書・成果物・ルールを写す launchd ランナー（毎日 6:10）。
#
# 何をする: scripts/jarvis_agent_team_drive_sync.py を動かす（git の docs/AIエージェントチーム/ などを
#   Drive の写し先へ片方向で写す。リポは書き換えない。Drive 側にしか無いファイルは消さない）。
#   ブラウザ（Selenium など）・画面・ロック解除は使わない。Drive は手元に同期されたフォルダへの
#   ファイル書き込みだけなので、画面なし（ログイン後のバックグラウンド）で動く。
#   同期衝突を見つけた時だけ #ops に Webhook で知らせる（Python 側）。
# いつ動く: 毎日 6:10 JST（launchd/install_agent_team_drive_sync_launchd.sh が作る plist から、引数なしで呼ばれる）。
#
# 前提: 写し先は config/profile.yaml の paths.agent_hub_drive か環境変数 AGENT_HUB_DRIVE（Python 側が読む）。
#
# 要る設定（どれも省略時は従来どおりの動き）:
#   JARVIS_PRIVATE_ENV_FILE        秘密の .env（既定: <リポ>/.env.jarvis_private）。無くても止まらない（従来どおり）
#                                  中の #ops 用 Webhook などを環境変数として Python に渡す。値も読込時の出力もログに出さない
#   AGENT_TEAM_DRIVE_SYNC_PYTHON   使う Python。無ければ JARVIS_PYTHON（従来の名前）、
#                                  それも無ければ $HOME/selenium_env/venv/bin/python。.env 側に書いても効く
#   AGENT_TEAM_DRIVE_SYNC_RUNNER_DRY_RUN=1
#                                  Python を起動せず、使う Python・.env の場所・引数だけ表示して 0 で終わる
#   見本: config/agent_team_drive_sync_runner.example.env
#
# 引数: 無ければ何も付けない（launchd と同じ＝本番の同期）。付ければそのまま Python に渡す（例: --dry-run）。
#
# 手で動かす:
#   AGENT_TEAM_DRIVE_SYNC_RUNNER_DRY_RUN=1 launchd/agent_team_drive_sync_runner.sh   # 設定の確かめだけ
#   launchd/agent_team_drive_sync_runner.sh --dry-run                                # Drive に書かず差分を表示
#   launchd/agent_team_drive_sync_runner.sh                                          # 本番と同じ（Drive に写す）
# テスト: scripts/tests/test_agent_team_drive_sync_runner.py
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

ENV_FILE="${JARVIS_PRIVATE_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}"
ENV_STATE="無し（読まずに続ける）"
if [[ -f "$ENV_FILE" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE" >/dev/null 2>&1
  set +a
  ENV_STATE="読込済み・値は出さない"
fi

PYTHON_BIN="${AGENT_TEAM_DRIVE_SYNC_PYTHON:-${JARVIS_PYTHON:-${HOME}/selenium_env/venv/bin/python}}"
SCRIPT="${REPO_DIR}/scripts/jarvis_agent_team_drive_sync.py"

if [[ "${AGENT_TEAM_DRIVE_SYNC_RUNNER_DRY_RUN:-}" == "1" ]]; then
  echo "agent_team_drive_sync_runner: dry-run（Python は起動しない）"
  echo "  python: ${PYTHON_BIN}"
  echo "  env:    ${ENV_FILE}（${ENV_STATE}）"
  echo "  script: ${SCRIPT}"
  echo "  args:   $*"
  exit 0
fi

exec "$PYTHON_BIN" "$SCRIPT" "$@"
