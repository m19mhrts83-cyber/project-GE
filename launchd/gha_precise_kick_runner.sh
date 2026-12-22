#!/bin/zsh
# GHA 定刻キック（10 分おき）。時刻が要る workflow を定刻に workflow_dispatch で起動する（AI なし）
#
# 何をする: scripts/jarvis_gha_precise_kick.py を1回呼ぶだけ。対象の workflow・時刻・猶予は
#   config/gha_precise_kick.yaml、判定の中身は Python 側の先頭コメントが正本。
#   Python は gh（GitHub CLI）で実行一覧を読み、今日の定刻枠がまだなら gh workflow run で起こす。
#   状態は <リポ>/.jarvis_state/gha_precise_kick.json。終了コードは Python のまま。
# いつ動く: launchd 10 分おき（~/Library/LaunchAgents/com.matsunoma.jarvis.gha-precise-kick.plist が
#   引数なしで呼ぶ。登録は scripts/install_gha_precise_kick_launchd.sh。このランナーは登録を変えない）。
# 画面: 使わない。Selenium も Chrome も呼ばず、gh と Python だけ（ロック中・画面なしでもそのまま動く）。
#   Python の既定が selenium_env の venv なのは Jarvis 共通の Python（PyYAML 入り）をそこに置いているからで、
#   Selenium は呼ばない。
# 秘密: このランナーは .env を読まない。GitHub の認証は gh 自身のログイン（gh auth login 済み）を使う。
# ログ: plist の ~/Library/Logs/jarvis_gha_precise_kick/launchd.out.log / launchd.err.log。
#
# 要る設定（どれも省略時は従来どおりの動き）:
#   GHA_PRECISE_KICK_PYTHON   使う Python。無ければ JARVIS_PYTHON（従来の名前）、それも無ければ
#                             $HOME/selenium_env/venv/bin/python。そこに実行できる Python が無ければ PATH の python3
#   GHA_PRECISE_KICK_GH_DIR   gh がある置き場（PATH の先頭に足す。既定: $HOME/bin。launchd の PATH には入らないため）
#   JARVIS_GHA_PRECISE_KICK_DISABLE=1   キックを止める（Python 側が読む。何も起こさず 0 で終わる）
#   GHA_PRECISE_KICK_RUNNER_DRY_RUN=1   Python を起動せず、呼ぶコマンドだけ表示して 0 で終わる（何も書かない）
#   引数はそのまま Python へ渡す（例: --dry-run で「起こす予定」だけ表示・状態ファイルも書かない）。
#
# 手で動かす（リポのどこからでも）:
#   GHA_PRECISE_KICK_RUNNER_DRY_RUN=1 launchd/gha_precise_kick_runner.sh   # 設定の確かめだけ（何も呼ばない）
#   launchd/gha_precise_kick_runner.sh --dry-run                           # gh で読むだけ・起動しない
#   launchd/gha_precise_kick_runner.sh                                     # 本番と同じ（定刻枠なら workflow を起動する）
# 止める: JARVIS_GHA_PRECISE_KICK_DISABLE=1。定期実行ごと止めるのは
#   launchctl bootout gui/$(id -u)/com.matsunoma.jarvis.gha-precise-kick（人の判断で）。
# テスト: scripts/tests/test_gha_precise_kick_runner.py
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"
# gh は ~/bin にある（launchd の PATH には入らない）
GH_DIR="${GHA_PRECISE_KICK_GH_DIR:-${HOME}/bin}"
export PATH="${GH_DIR}:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"

PY="${GHA_PRECISE_KICK_PYTHON:-${JARVIS_PYTHON:-${HOME}/selenium_env/venv/bin/python}}"
[[ -x "$PY" ]] || PY="$(command -v python3 || true)"
if [[ -z "$PY" ]]; then
  echo "gha_precise_kick_runner: Python が見つからない（GHA_PRECISE_KICK_PYTHON か JARVIS_PYTHON で指定）" >&2
  exit 1
fi
SCRIPT="$REPO_DIR/scripts/jarvis_gha_precise_kick.py"

if [[ "${GHA_PRECISE_KICK_RUNNER_DRY_RUN:-}" == "1" ]]; then
  echo "gha_precise_kick_runner: dry-run（Python は起動しない）"
  echo "  repo: ${REPO_DIR}"
  echo "  gh_dir: ${GH_DIR}"
  echo "  python: ${PY}"
  echo "  disable: ${JARVIS_GHA_PRECISE_KICK_DISABLE:-0}"
  echo "  run: $PY $SCRIPT${*:+ $*}"
  exit 0
fi

exec "$PY" "$SCRIPT" "$@"
