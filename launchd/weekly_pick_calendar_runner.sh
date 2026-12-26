#!/bin/zsh
# 今週の9件（Nody /week）に出すカレンダー3週間分を sync_meta へ置く launchd ランナー（日曜 16:30・毎朝 6:30）
#
# 何をする: scripts/jarvis_weekly_pick_calendar.py を1回呼ぶ（既定は --publish＝Google カレンダーを読み、
#   Supabase の sync_meta.weekly_pick_calendar に件名と時刻だけ置く）。中身の正本は Python 側の先頭コメント。
#   カレンダーは読むだけ（予定の作成・削除なし）。送信なし。
# 入れる物: Google の認証（215_kamiooya/C1_cursor/1b_Cursorマニュアル/ の credentials.json と
#   token_calendar.json。リポには入れない）と、秘密の .env（Supabase の URL と鍵）。
# 画面: 使わない。Selenium・画面操作・ロック解除は無い。Python の既定が selenium_env の venv なのは
#   Jarvis 共通の Python（google-api・supabase 入り）をそこに置いているからで、Selenium は呼ばない。
#   トークンが切れて認可し直しが要る時は、ブラウザを開いて待ち続けず、終了コード 3 で終わる
#   （WEEKLY_PICK_CALENDAR_NO_BROWSER=1 を既定で渡す）。直すのは人が手で1回:
#     <Python> scripts/jarvis_weekly_pick_calendar.py --dry-run   # ブラウザが開くので認可する
# 秘密: JARVIS_SUPABASE_URL・JARVIS_SUPABASE_SERVICE_ROLE_KEY を秘密の .env（二層の「共通」側＝
#   リポ直下の .env.jarvis_private）から環境変数として読む。値も読込時の出力もログに出さない。
#   .env が無くても止まらない（--publish で鍵が無ければ Python が終了コード 2 で終わる）。
# 個別の設定（アカウント・カレンダー・家族の色分け語）も同じ .env か環境変数に書く。
#   見本: config/weekly_pick_calendar_runner.example.env（実際の値・メール・名前はリポに書かない）
#
# 要る設定（どれも省略時は従来どおりの動き）:
#   WEEKLY_PICK_CALENDAR_DISABLE=1        Python を起動せず "disabled" を出して 0 で終わる（環境変数でも .env でも効く）
#   WEEKLY_PICK_CALENDAR_ENV_FILE         秘密の .env。無ければ JARVIS_PRIVATE_ENV_FILE、
#                                         それも無ければ <リポ>/.env.jarvis_private
#   WEEKLY_PICK_CALENDAR_PYTHON           使う Python。無ければ JARVIS_PYTHON（従来の名前）、
#                                         それも無ければ $HOME/selenium_env/venv/bin/python、
#                                         そこに実行できる Python が無ければ PATH の python3
#   WEEKLY_PICK_CALENDAR_NO_BROWSER       既定 1（認可切れでブラウザを開かない）。0 で従来どおり開く
#   WEEKLY_PICK_CALENDAR_LOGIN_HINT / WEEKLY_PICK_CALENDAR_ID / WEEKLY_PICK_CALENDAR_FAMILY_KEYWORDS
#                                         Python 側の設定（そのまま渡る。意味は Python の先頭コメント）
#   WEEKLY_PICK_CALENDAR_RUNNER_DRY_RUN=1 Python を起動せず、呼ぶコマンドだけ表示して 0 で終わる
#
# 引数: 渡すとそのまま Python へ渡す（無ければ --publish。launchd は引数なし）。例: --dry-run
# 終了コード: Python のまま（0=成功 / 1=想定外 / 2=設定不足 / 3=認可し直しが要る）。Python が無ければ 127。
#
# launchd: ~/Library/LaunchAgents/com.matsunoma.jarvis.weekly-pick-calendar.plist が引数なしで呼ぶ。
#   登録は scripts/install_weekly_pick_calendar_launchd.sh（このランナーは登録を変えない）。
#   ログは ~/Library/Logs/weekly_pick_calendar/launchd.out.log / launchd.err.log。
#
# 手で動かす（リポのどこからでも）:
#   WEEKLY_PICK_CALENDAR_RUNNER_DRY_RUN=1 launchd/weekly_pick_calendar_runner.sh   # 設定の確かめだけ（何も呼ばない）
#   launchd/weekly_pick_calendar_runner.sh --dry-run                               # カレンダーを読むだけ（置かない）
#   launchctl kickstart gui/$(id -u)/com.matsunoma.jarvis.weekly-pick-calendar      # 本番と同じ1回
# テスト: scripts/tests/test_weekly_pick_calendar_runner.py
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

[[ "${WEEKLY_PICK_CALENDAR_DISABLE:-0}" == "1" ]] && { echo "disabled"; exit 0; }

ENV_FILE="${WEEKLY_PICK_CALENDAR_ENV_FILE:-${JARVIS_PRIVATE_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}}"
ENV_STATE="無し（読まずに続ける）"
if [[ -f "$ENV_FILE" ]]; then
  emulate -R sh -c "set -a; . '${ENV_FILE}'; set +a" >/dev/null 2>&1 || true
  ENV_STATE="読込済み・値は出さない"
fi
[[ "${WEEKLY_PICK_CALENDAR_DISABLE:-0}" == "1" ]] && { echo "disabled"; exit 0; }

export PATH="$HOME/bin:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
export WEEKLY_PICK_CALENDAR_NO_BROWSER="${WEEKLY_PICK_CALENDAR_NO_BROWSER:-1}"

PY="${WEEKLY_PICK_CALENDAR_PYTHON:-${JARVIS_PYTHON:-${HOME}/selenium_env/venv/bin/python}}"
[[ -x "$PY" ]] || PY="$(command -v python3 || true)"
SCRIPT="${REPO_DIR}/scripts/jarvis_weekly_pick_calendar.py"
(( $# )) || set -- --publish
CMD=("${PY:-python3}" "$SCRIPT" "$@")

if [[ "${WEEKLY_PICK_CALENDAR_RUNNER_DRY_RUN:-}" == "1" ]]; then
  echo "weekly_pick_calendar_runner: dry-run（Python は起動しない）"
  echo "  env: ${ENV_FILE}（${ENV_STATE}）"
  echo "  no_browser: ${WEEKLY_PICK_CALENDAR_NO_BROWSER}"
  echo "  cmd: ${CMD[*]}"
  exit 0
fi

if [[ -z "$PY" ]]; then
  echo "weekly_pick_calendar_runner: Python が見つからない（WEEKLY_PICK_CALENDAR_PYTHON を設定する）" >&2
  exit 127
fi
exec "${CMD[@]}"
