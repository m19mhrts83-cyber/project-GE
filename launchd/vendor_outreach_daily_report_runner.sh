#!/bin/zsh
# 業者開拓の日報（アイテム524）の launchd ランナー — 毎朝、S2/S9 の送った先・未送信の理由・持ち越しを
# PDF と本文(.txt)にするだけ。
#
# 何をする: scripts/jarvis_vendor_outreach_daily_report.py を1回呼ぶ（既定は引数なし＝HTML・PDF・本文を作るだけ）。
#   集計の中身・出力の形は Python 側の先頭コメントが正本。
# 投稿: ここではしない（Orca のペド隊長が 8:05 に出す）。逃げ道: JARVIS_VENDOR_DAILY_REPORT_POST=1 で従来の --post。
# 読むだけ（送信・台帳書換なし）。出力: ~/.jarvis_reports/vendor_outreach_daily/（社名入りなのでリポには入れない。
#   置き場は Python 側が JARVIS_VENDOR_DAILY_OUT で変えられる）
# 画面: 使わない。Selenium・画面操作・ロック解除は無い。PDF は Chrome の画面なし印刷
#   （--headless=new --print-to-pdf。Chrome の場所は JARVIS_CHROME）で作り、窓は出ない。
#   Mac のログイン中セッションなら画面ロック中でも動く。Python の既定が selenium_env の venv なのは
#   Jarvis 共通の Python（supabase・PyYAML 入り）をそこに置いているからで、Selenium は呼ばない。
# 秘密: Supabase の URL と鍵（JARVIS_SUPABASE_URL・JARVIS_SUPABASE_SERVICE_ROLE_KEY）と、--post の時だけ
#   Slack（SLACK_BOT_TOKEN ほか Python 側が読む物）を、秘密の .env（二層の「共通」側＝リポ直下の
#   .env.jarvis_private）から環境変数として読む。値も読込時の出力もログに出さない。.env が無くても止まらない。
# いつ動く: 毎朝 8:00（~/Library/LaunchAgents/com.matsunoma.jarvis.vendor-outreach-daily-report.plist が
#   引数なしで呼ぶ。登録は scripts/install_vendor_outreach_daily_report_launchd.sh。このランナーは登録を変えない）。
#   寝起き直後のネット未接続に備え、名前が引けるまで最大3分待ってから始める（待っても繋がらなければそのまま走る）。
# ログ: 実行ごとの出力は <ログ置き場>/run_YYYYMMDD.log（既定 ~/Library/Logs/jarvis_vendor_outreach_daily、14日で消す）。
#   ランナー自身のエラーは plist の launchd.out.log / launchd.err.log（同じ置き場）。
#
# 要る設定（どれも省略時は従来どおりの動き）:
#   JARVIS_VENDOR_DAILY_REPORT_DISABLE=1   Python を起動せず "disabled" をログに残して 0 で終わる
#                                          （環境変数でも .env に書いても効く）
#   JARVIS_VENDOR_DAILY_REPORT_POST=1      従来の --post（#report へ投稿）を付ける
#   VENDOR_DAILY_REPORT_ENV_FILE           秘密の .env。無ければ JARVIS_PRIVATE_ENV_FILE、
#                                          それも無ければ <リポ>/.env.jarvis_private。無くても止まらない
#   VENDOR_DAILY_REPORT_PYTHON             使う Python。無ければ JARVIS_PYTHON（従来の名前）、
#                                          それも無ければ $HOME/selenium_env/venv/bin/python。
#                                          そこに実行できる Python が無ければ PATH の python3。.env 側に書いても効く
#   VENDOR_DAILY_REPORT_LOG_DIR            ログ置き場（既定: $HOME/Library/Logs/jarvis_vendor_outreach_daily）
#   VENDOR_DAILY_REPORT_LOG_KEEP_DAYS      run_*.log を残す日数（既定: 14）
#   VENDOR_DAILY_REPORT_NET_WAIT_TRIES     ネット待ちの回数（既定: 18。0 で待たない）。1回の間隔は JARVIS_NET_WAIT_STEP_SEC（既定 10秒）
#   JARVIS_VENDOR_LEDGER_BACKEND           台帳の読み先（既定: supabase。Python へそのまま渡す）
#   VENDOR_DAILY_REPORT_RUNNER_DRY_RUN=1   Python を起動せず、呼ぶコマンドだけ表示して 0 で終わる（ログにも書かない・ネットも待たない）
#   見本: config/vendor_outreach_daily_report_runner.example.env
#
# 引数: 渡すとそのまま Python へ渡す（launchd は引数なし＝従来どおり）。例: --no-pdf / --date YYYY-MM-DD / --dry-run
#
# 手で動かす（リポのどこからでも）:
#   VENDOR_DAILY_REPORT_RUNNER_DRY_RUN=1 launchd/vendor_outreach_daily_report_runner.sh   # 設定の確かめだけ（何も呼ばない）
#   launchd/vendor_outreach_daily_report_runner.sh --no-pdf                               # 集計と HTML・本文だけ（投稿なし）
#   launchd/vendor_outreach_daily_report_runner.sh                                        # 本番と同じ（PDF まで・投稿なし）
#   tail -n 30 ~/Library/Logs/jarvis_vendor_outreach_daily/run_$(date +%Y%m%d).log
# 止める: 一時は JARVIS_VENDOR_DAILY_REPORT_DISABLE=1 を .env.jarvis_private に書く。
#   定期実行ごと止めるのは launchctl bootout gui/$(id -u)/com.matsunoma.jarvis.vendor-outreach-daily-report（人の判断で）。
# テスト: scripts/tests/test_vendor_outreach_daily_report_runner.py
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

ENV_FILE="${VENDOR_DAILY_REPORT_ENV_FILE:-${JARVIS_PRIVATE_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}}"
ENV_STATE="無し（読まずに続ける）"
if [[ -f "$ENV_FILE" ]]; then
  emulate -R sh -c "set -a; . '${ENV_FILE}'; set +a" >/dev/null 2>&1 || true
  ENV_STATE="読込済み・値は出さない"
fi

export PATH="$HOME/bin:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"

PY="${VENDOR_DAILY_REPORT_PYTHON:-${JARVIS_PYTHON:-${HOME}/selenium_env/venv/bin/python}}"
[[ -x "$PY" ]] || PY="$(command -v python3 || true)"
SCRIPT="${REPO_DIR}/scripts/jarvis_vendor_outreach_daily_report.py"
POST_ARGS=()
[[ "${JARVIS_VENDOR_DAILY_REPORT_POST:-}" == "1" ]] && POST_ARGS=(--post)
CMD=("${PY:-python3}" "$SCRIPT" "${POST_ARGS[@]}" "$@")
export JARVIS_VENDOR_LEDGER_BACKEND="${JARVIS_VENDOR_LEDGER_BACKEND:-supabase}"

LOG_DIR="${VENDOR_DAILY_REPORT_LOG_DIR:-${HOME}/Library/Logs/jarvis_vendor_outreach_daily}"
KEEP_DAYS="${VENDOR_DAILY_REPORT_LOG_KEEP_DAYS:-14}"
NET_TRIES="${VENDOR_DAILY_REPORT_NET_WAIT_TRIES:-18}"

if [[ "${VENDOR_DAILY_REPORT_RUNNER_DRY_RUN:-}" == "1" ]]; then
  echo "vendor_outreach_daily_report_runner: dry-run（Python は起動しない）"
  echo "  env: ${ENV_FILE}（${ENV_STATE}）"
  echo "  log: ${LOG_DIR}/run_$(date +%Y%m%d).log（${KEEP_DAYS}日で消す）"
  echo "  disable: ${JARVIS_VENDOR_DAILY_REPORT_DISABLE:-0}  post: ${JARVIS_VENDOR_DAILY_REPORT_POST:-0}"
  echo "  ledger: ${JARVIS_VENDOR_LEDGER_BACKEND}  net_wait: ${NET_TRIES}回"
  echo "  cmd: ${CMD[*]}"
  exit 0
fi

# Mac が寝ていた朝は、起きた直後（ネット未接続）に取り逃しの回が走り DNS で落ちる（2026-12-19 08:27・314 週次）。
# 名前が引けるまで最大 3 分待ってから始める。待っても繋がらなければそのまま走らせ、失敗はログに残す。
wait_network() {
  local url="${JARVIS_SUPABASE_URL:-https://slack.com}" i
  (( NET_TRIES > 0 )) || return 0
  for (( i = 1; i <= NET_TRIES; i++ )); do
    /usr/bin/curl -s -o /dev/null --max-time 5 "$url" && return 0
    sleep "${JARVIS_NET_WAIT_STEP_SEC:-10}"
  done
  return 1
}

mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/run_$(date +%Y%m%d).log"
rc=0
{
  echo "======== $(date '+%Y-%m-%d %H:%M:%S') ========"
  if [[ "${JARVIS_VENDOR_DAILY_REPORT_DISABLE:-0}" == "1" ]]; then
    echo "業者開拓の日報: disabled（ランナーで止めた）"
  elif [[ -z "$PY" ]]; then
    echo "vendor_outreach_daily_report_runner: Python が見つからない（VENDOR_DAILY_REPORT_PYTHON か JARVIS_PYTHON で指定）"
    rc=1
  else
    wait_network || echo "# network not ready after wait（そのまま実行）"
    "${CMD[@]}" || rc=$?
  fi
} >>"$LOG" 2>&1
# ログは KEEP_DAYS 日分だけ残す（失敗した回もここまで来る）
find "$LOG_DIR" -name 'run_*.log' -mtime +"$KEEP_DAYS" -delete 2>/dev/null || true
exit "$rc"
