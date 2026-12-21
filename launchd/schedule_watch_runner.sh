#!/bin/zsh
# 定時の見張り（アイテム419）の launchd ランナー — 全室の定時を外から集めて判定する
# （30分ごと・AI なし・Slack に出さない）。
#
# 何をする: scripts/jarvis_schedule_watch.py を1回呼ぶ（既定の引数は run --apply --quiet）。
#   集める物・判定・書く物は Python 側の先頭コメントと config/schedule_watch.yaml が正本。
# 結果: .jarvis_state/schedule_watch.json（315 の「異常→1手」が読む）と Supabase schedule_heartbeats（/schedule-watch）
# 画面: 使わない。orca・gh・launchctl の CLI と Supabase の REST を呼ぶだけで、Selenium・画面操作・
#   ロック解除は無い。Python の既定が selenium_env の venv なのは、Jarvis 共通の Python（3.11・PyYAML 入り）を
#   そこに置いているからで、Selenium は呼ばない。PyYAML の入った python3 なら何でも動く。
#   Mac のログイン中セッションなら画面ロック中でも動く（gh の認証はログインキーチェーンを読む）。
# 秘密: Supabase の URL と鍵（JARVIS_SUPABASE_URL・JARVIS_SUPABASE_SERVICE_ROLE_KEY）と、
#   config/schedule_watch.yaml が ${...} で読む個人設定（SCHEDULE_WATCH_LAUNCHD_PREFIX・
#   SCHEDULE_WATCH_FAMILY_JOB_PREFIX。見本は config/personal.example.env）を、秘密の .env
#   （二層の「共通」側＝リポ直下の .env.jarvis_private）から環境変数として読む。値も読込時の出力もログに出さない。
#   .env が無くても止まらない（Python 側が Supabase に書けなければ「書けず」と残す）。
# いつ動く: 30分ごと＋ログイン時（~/Library/LaunchAgents/com.matsunoma.jarvis.schedule-watch.plist が
#   引数なしで呼ぶ）。登録・停止は launchctl bootstrap/bootout（このランナーは登録を変えない）。
# ログ: 実行ごとの出力は <ログ置き場>/run_YYYYMMDD.log（既定 ~/Library/Logs/jarvis_schedule_watch、14日で消す）。
#   ランナー自身のエラーは plist の launchd.out.log / launchd.err.log（同じ置き場）。
#
# 要る設定（どれも省略時は従来どおりの動き）:
#   JARVIS_SCHEDULE_WATCH_DISABLE=1   Python を起動せず "disabled" をログに残して 0 で終わる
#                                     （環境変数でも .env に書いても効く）
#   SCHEDULE_WATCH_ENV_FILE           秘密の .env。無ければ JARVIS_PRIVATE_ENV_FILE、
#                                     それも無ければ <リポ>/.env.jarvis_private。無くても止まらない
#   SCHEDULE_WATCH_PYTHON             使う Python。無ければ JARVIS_PYTHON（従来の名前）、
#                                     それも無ければ $HOME/selenium_env/venv/bin/python。
#                                     そこに実行できる Python が無ければ PATH の python3。.env 側に書いても効く
#   SCHEDULE_WATCH_LOG_DIR            ログ置き場（既定: $HOME/Library/Logs/jarvis_schedule_watch）
#   SCHEDULE_WATCH_LOG_KEEP_DAYS      run_*.log を残す日数（既定: 14）
#   SCHEDULE_WATCH_RUNNER_DRY_RUN=1   Python を起動せず、呼ぶコマンドだけ表示して 0 で終わる（ログにも書かない）
#   見本: config/schedule_watch_runner.example.env
#
# 引数: 渡すとそのまま Python へ渡す（launchd は引数なし＝従来どおり run --apply --quiet）。
#
# 手で動かす（リポのどこからでも）:
#   SCHEDULE_WATCH_RUNNER_DRY_RUN=1 launchd/schedule_watch_runner.sh   # 設定の確かめだけ（何も呼ばない）
#   launchd/schedule_watch_runner.sh run                               # 集めて判定して一覧をログへ（書かない）
#   launchd/schedule_watch_runner.sh                                   # 本番と同じ（状態ファイルと Supabase へ書く）
#   tail -n 30 ~/Library/Logs/jarvis_schedule_watch/run_$(date +%Y%m%d).log
# 止める: 一時は JARVIS_SCHEDULE_WATCH_DISABLE=1 を .env.jarvis_private に書く。
#   定期実行ごと止めるのは launchctl bootout gui/$(id -u)/com.matsunoma.jarvis.schedule-watch（人の判断で）。
# テスト: scripts/tests/test_schedule_watch_runner.py
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

ENV_FILE="${SCHEDULE_WATCH_ENV_FILE:-${JARVIS_PRIVATE_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}}"
ENV_STATE="無し（読まずに続ける）"
if [[ -f "$ENV_FILE" ]]; then
  emulate -R sh -c "set -a; . '${ENV_FILE}'; set +a" >/dev/null 2>&1 || true
  ENV_STATE="読込済み・値は出さない"
fi

# gh・orca は launchd の PATH に入らない
export PATH="$HOME/bin:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"

PY="${SCHEDULE_WATCH_PYTHON:-${JARVIS_PYTHON:-${HOME}/selenium_env/venv/bin/python}}"
[[ -x "$PY" ]] || PY="$(command -v python3 || true)"
SCRIPT="${REPO_DIR}/scripts/jarvis_schedule_watch.py"
(( $# )) || set -- run --apply --quiet
CMD=("${PY:-python3}" "$SCRIPT" "$@")

LOG_DIR="${SCHEDULE_WATCH_LOG_DIR:-${HOME}/Library/Logs/jarvis_schedule_watch}"
KEEP_DAYS="${SCHEDULE_WATCH_LOG_KEEP_DAYS:-14}"

if [[ "${SCHEDULE_WATCH_RUNNER_DRY_RUN:-}" == "1" ]]; then
  echo "schedule_watch_runner: dry-run（Python は起動しない）"
  echo "  env: ${ENV_FILE}（${ENV_STATE}）"
  echo "  log: ${LOG_DIR}/run_$(date +%Y%m%d).log（${KEEP_DAYS}日で消す）"
  echo "  disable: ${JARVIS_SCHEDULE_WATCH_DISABLE:-0}"
  echo "  cmd: ${CMD[*]}"
  exit 0
fi

mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/run_$(date +%Y%m%d).log"
rc=0
{
  echo "======== $(date '+%Y-%m-%d %H:%M:%S') ========"
  if [[ "${JARVIS_SCHEDULE_WATCH_DISABLE:-0}" == "1" ]]; then
    echo "定時の見張り: disabled（ランナーで止めた）"
  elif [[ -z "$PY" ]]; then
    echo "schedule_watch_runner: Python が見つからない（SCHEDULE_WATCH_PYTHON か JARVIS_PYTHON で指定）"
    rc=1
  else
    "${CMD[@]}" || rc=$?
  fi
} >>"$LOG" 2>&1
# ログは KEEP_DAYS 日分だけ残す（失敗した回もここまで来る）
find "$LOG_DIR" -name 'run_*.log' -mtime +"$KEEP_DAYS" -delete 2>/dev/null || true
exit "$rc"
