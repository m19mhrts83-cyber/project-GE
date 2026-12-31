#!/bin/zsh
# Jarvis Dashboard → Supabase の日次 push ランナー（lanes／finance を含む・毎日 12:30）。
#
# 何をする: 下の 8 工程を上から順に 1 回ずつ動かす。AI は呼ばない（どれも Python のスクリプト）。
#   1. jarvis_card_debit_watch.py --fetch-vpass-if-pending  カード引落ウォッチ（金額か引落日が未確定の時だけ Vpass を開く）
#   2. jarvis_westudy_weekly_check.py --mark-checked         WeStudy 取込 CI の連続成功を毎回進める（同じ run は重複しない）
#   3. jarvis_situation_watch.py                             状況ウォッチ（1 の結果をホームのピンへ載せる）
#   4. jarvis_dashboard_push.py                              本体。ダッシュボードの各画面の写しを Supabase へ
#   5. jarvis_ai_usage_snapshot.py --push                    611 AI 使用量のいまの値（4 が成功した時だけ）
#   6. jarvis_ai_token_kpi.py --push                         649 AI のトークン消費（直近 8 日。4 の成否に関係なく）
#   7. jarvis_ui_cycle_814.py --post                         814 の点検（異常の時だけ Slack #ops）
#   8. jarvis_ui_cycle_814_815.py --agent 815 --post         815 の点検（同上）
#   どの工程にも時間の上限があり、固まったら子ごと止めて次へ進む（814 2026-12-27）。4 以外の失敗は 1 行残して続ける。
#   終了コードは 4（push）の終了コード（上限で止めた時は 124）。7・8 にも同じ値を渡す（814 Q3=A）。
#   ★引数なしの実行は本番（Supabase を書き、問題があれば #ops へ出す）。確かめるだけなら --check か --dry-run。
# いつ動く: 毎日 12:30（launchd/install_dashboard_push_launchd.sh が作る plist com.matsunoma.jarvis.dashboard-push から、
#   引数なしで呼ばれる）。
# ログ: 1 回ごとに <ログ置き場>/push_YYYYmmdd_HHMMSS.log（既定 $HOME/Library/Logs/jarvis_dashboard）。
#   最初の行が「# start」、最後の行が「# end exit=N」。launchd 自身の出力は同じ置き場の launchd.{out,err}.log。
#
# 画面: Selenium は使わない（既定の Python が selenium_env にあるのは Jarvis 共通の置き場だから）。画面のロック解除も要らない。
#   画面（Chrome）を開くのは 1 の Vpass の読取だけ（Playwright・専用プロファイル）。既定は画面あり（従来どおり）。
#   - VPASS_PAYMENT_HEADLESS=1   Vpass を画面なし（headless）で開く。同じ部品（専用 Chrome の --headless=new →
#                                Playwright の CDP 接続）で、手元の頁の起動と読取は動いた（2027-01-01・約 3 秒）。
#                                ただし画面なしの Chrome は名乗り（User-Agent）に HeadlessChrome が出るので、
#                                サイト側で弾かれうる。Vpass の実サイトでは未確認なので既定にはしない
#   - DASH_PUSH_FETCH_VPASS=0    Vpass を開かない（1 は Gmail と記録だけで計算）。ログインしていない時などの逃げ道
#   ほかの工程は API・ファイル・CLI だけで、画面なしで動く。launchd の gui ドメインで動くので、Mac にログインしている
#   （画面ロック中はよい）ことが前提。Vpass で追加の本人確認が出た時は、画面の有無によらず自動では通れない。
#
# 要る設定（どれも省略時は従来どおり。見本: config/dashboard_push_runner.example.env）:
#   JARVIS_PRIVATE_ENV_FILE    秘密の .env（既定: <リポ>/.env.jarvis_private）。無くても止まらない（従来どおり）。環境変数だけで効く
#   JARVIS_PYTHON_MAC          使う Python（既定: $HOME/selenium_env/venv/bin/python）。.env に書いても効く
#   JARVIS_DASHBOARD_LOG_DIR   ログの置き場（既定: $HOME/Library/Logs/jarvis_dashboard）。
#                              7・8 の点検と plist は既定の置き場を見るので、変えるのは試しの時だけ
#   DASH_PUSH_LIMIT_SEC        4 の時間の上限（秒。既定 2400）。ほかの工程の上限は下の本文に書いた値
#   DASH_PUSH_TIMEOUT_BIN      時間の上限に使う timeout（既定: /usr/bin/timeout）
#   JARVIS_ORCA_BIN_DIR        6 で PATH の先頭に足す Orca CLI の置き場（既定: /Applications/Orca.app/Contents/Resources/bin）
#   DASH_PUSH_FETCH_VPASS      0 で 1 の Vpass を開かない（既定 1）
#   VPASS_PAYMENT_HEADLESS     1 で Vpass を画面なしで開く（既定 空＝画面あり。jarvis_vpass_payment_fetch.py の設定）
#   JARVIS_UI_CYCLE_DISABLE    1 で 7・8 の点検を止める
# 秘密の読み方: 秘密の .env を読んで環境変数で子へ渡す（各スクリプトも同じ .env を読む二層の形）。
#   必ず要る名前は下の REQUIRED_ENV（Supabase の URL と鍵）。Vpass を開く時は VPASS_ID・VPASS_PASSWORD も要る。
#   値はログにも画面にも出さない。空白を含む値は引用符で囲む（囲まないと、その行だけ読めない。
#   読めない行があっても止まらず、ログに「読めない行がある」とだけ残し、値の切れ端は出さない）。
#
# 使い方:
#   launchd/dashboard_push_runner.sh --check     # 設定の確かめだけ（工程も通信も動かさない・ログも作らない）。足りなければ終了コード 1
#   launchd/dashboard_push_runner.sh --dry-run   # 動かす工程とコマンドを表示するだけ（何も動かさない・ログも作らない）
#   launchd/dashboard_push_runner.sh             # 本番と同じ（Supabase を書く・異常時は #ops）
#   工程を 1 本だけ試す時は、各 Python を --dry-run 等で直接呼ぶ（docs/運用コマンド一覧.md の 814・カード引落の節）
# 失敗時の見方: 今日の push_*.log を開き、「# … exit=N (continue)」「# time limit …」「# dashboard_push exit=N」の行を探す。
#   「# end exit=…」が無ければ runner ごと止まった（launchd.err.log を見る）。push が落ちた日も 7・8 が #ops に出す。
#   Supabase の鍵が無いと 4 が落ちる。--check で何が足りないかが分かる。
# テスト: scripts/tests/test_dashboard_push_runner.py（設定・引数・dry-run）、test_dashboard_push_runner_814.py（点検まで届くこと）
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

REQUIRED_ENV=(JARVIS_SUPABASE_URL JARVIS_SUPABASE_SERVICE_ROLE_KEY)
VPASS_ENV=(VPASS_ID VPASS_PASSWORD)

MODE=run
if (( $# > 0 )); then
  case "$1" in
    --check) MODE=check ;;
    --dry-run) MODE=dry ;;
    -h|--help)
      sed -n '2,/^set -euo/p' "$0" | sed -e '$d' -e 's/^# \{0,1\}//'
      exit 0 ;;
    *) echo "dashboard_push_runner: 知らない引数: $1（--check / --dry-run / --help）" >&2; exit 2 ;;
  esac
  (( $# == 1 )) || { echo "dashboard_push_runner: $1 はほかの引数と一緒に使えない" >&2; exit 2; }
fi

ENV_FILE="${JARVIS_PRIVATE_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}"
ENV_STATE="無し（読まずに続ける）"
if [[ -f "$ENV_FILE" ]]; then
  ENV_STATE="読込済み"
  # zsh のエラー文には値の切れ端が混ざるので、文は出さず「読めない行がある」とだけ残す
  [[ -z "$( (source "$ENV_FILE") 2>&1 >/dev/null || true )" ]] || ENV_STATE="読めない行がある（引用符を確認）"
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE" >/dev/null 2>&1 || true
  set +a
fi

PY="${JARVIS_PYTHON_MAC:-${HOME}/selenium_env/venv/bin/python}"
LOG_DIR="${JARVIS_DASHBOARD_LOG_DIR:-${HOME}/Library/Logs/jarvis_dashboard}"
DEFAULT_LOG_DIR="${HOME}/Library/Logs/jarvis_dashboard"
TIMEOUT_BIN="${DASH_PUSH_TIMEOUT_BIN:-/usr/bin/timeout}"
ORCA_BIN_DIR="${JARVIS_ORCA_BIN_DIR:-/Applications/Orca.app/Contents/Resources/bin}"
PUSH_LIMIT_SEC="${DASH_PUSH_LIMIT_SEC:-2400}"
CARD_DEBIT_ARGS=(--fetch-vpass-if-pending)
[[ "${DASH_PUSH_FETCH_VPASS:-1}" != "0" ]] || CARD_DEBIT_ARGS=()
STAMP="$(date +%Y%m%d_%H%M%S)"
LOG="${LOG_DIR}/push_${STAMP}.log"

vpass_screen() {
  if (( ${#CARD_DEBIT_ARGS} == 0 )); then echo "開かない（DASH_PUSH_FETCH_VPASS=0）"
  elif [[ "${${VPASS_PAYMENT_HEADLESS:-}:l}" == (1|true|yes) ]]; then echo "画面なし（VPASS_PAYMENT_HEADLESS）"
  else echo "画面あり（既定）"; fi
}

if [[ "$MODE" == check ]]; then
  ng=0
  report() {  # report <0=OK> <文>
    if (( $1 == 0 )); then echo "  OK  $2"; else echo "  NG  $2"; ng=1; fi
  }
  echo "dashboard_push_runner: --check（工程・通信・送信・更新はしない）"
  rc=0; [[ "$ENV_STATE" == "読込済み" ]] || rc=1
  report $rc "秘密の .env: ${ENV_FILE}（${ENV_STATE}・値は出さない）"
  names=("${REQUIRED_ENV[@]}")
  (( ${#CARD_DEBIT_ARGS} == 0 )) || names+=("${VPASS_ENV[@]}")
  for name in "${names[@]}"; do
    rc=0; [[ -n "${(P)name:-}" ]] || rc=1
    report $rc "設定 ${name}: $( (( rc == 0 )) && echo あり || echo 未設定 )"
  done
  py_ok=0; [[ -x "$PY" ]] || py_ok=1
  report $py_ok "Python: ${PY}"
  if (( py_ok == 0 )); then
    rc=0; "$PY" -c 'import supabase' >/dev/null 2>&1 || rc=1
    report $rc "Python に supabase が入っている"
    if (( ${#CARD_DEBIT_ARGS} > 0 )); then
      rc=0; "$PY" -c 'import playwright' >/dev/null 2>&1 || rc=1
      report $rc "Python に playwright が入っている（Vpass 用）"
    fi
  fi
  rc=0; [[ -x "$TIMEOUT_BIN" ]] || rc=1
  report $rc "時間の上限の timeout: ${TIMEOUT_BIN}"
  for s in jarvis_card_debit_watch.py jarvis_westudy_weekly_check.py jarvis_situation_watch.py jarvis_dashboard_push.py \
           jarvis_ai_usage_snapshot.py jarvis_ai_token_kpi.py jarvis_ui_cycle_814.py jarvis_ui_cycle_814_815.py; do
    rc=0; [[ -f "${REPO_DIR}/scripts/${s}" ]] || rc=1
    report $rc "工程: ${s}"
  done
  echo "  --  Vpass の画面: $(vpass_screen)"
  echo "  --  ログ置き場: ${LOG_DIR}（$([[ -d "$LOG_DIR" ]] && echo あり || echo '無い・本番の初回に作る')）"
  [[ "$LOG_DIR" == "$DEFAULT_LOG_DIR" ]] || echo "  --  ※ 7・8 の点検は既定の置き場 ${DEFAULT_LOG_DIR} を見る"
  echo "  --  Orca CLI: $([[ -x "${ORCA_BIN_DIR}/orca" ]] && echo "${ORCA_BIN_DIR}/orca" || echo "置き場に無い（6 は PATH の orca を探す）")"
  echo "  --  push の時間の上限: ${PUSH_LIMIT_SEC} 秒／7・8 の点検: $([[ "${JARVIS_UI_CYCLE_DISABLE:-}" == 1 ]] && echo 止めている || echo 動かす)"
  exit $ng
fi

# どの工程が固まっても、点検と「# end」まで進むための時間上限（秒を超えたら子ごと止めて 124 を返す・814 2026-12-27）
limited() {
  local sec=$1 rc=0
  shift
  if [[ "$MODE" == dry ]]; then
    echo "  cmd(上限 ${sec}s): ${@:t}" >&3  # 工程の >/dev/null に飲まれないよう、表示は 3 番（元の標準出力）へ
    return 0
  fi
  "$TIMEOUT_BIN" -k 30 "$sec" "$@" || rc=$?
  if (( rc == 124 || rc == 137 )); then
    echo "# time limit ${sec}s: ${${@[2]:-$1}:t} を止めた $(date '+%H:%M:%S')" >&2
  fi
  return $rc
}

steps() {
  local S="${REPO_DIR}/scripts"
  # P0: カード引落収集（金額未確定なら Vpass も試す。失敗しても push は続ける）
  limited 900 "$PY" "${S}/jarvis_card_debit_watch.py" "${CARD_DEBIT_ARGS[@]}" || echo "# card_debit_watch exit=$? (continue)"
  # WeStudy 取込 CI の連続成功は --mark-checked でしか進まず、人が回さないと state が古いまま「失敗」と出続けた（314 2026-11-28）。ここで毎回進める（同じ run は重複カウントしない）
  limited 300 "$PY" "${S}/jarvis_westudy_weekly_check.py" --mark-checked >/dev/null || echo "# westudy_weekly_check exit=$? (continue)"
  limited 600 "$PY" "${S}/jarvis_situation_watch.py" || echo "# situation_watch exit=$? (continue)"
  # push が落ちても下の点検（と #ops）まで進む。終了コードは点検に渡し、runner の最後で返す（814 Q3=A 2026-12-26）
  push_rc=0
  limited "$PUSH_LIMIT_SEC" "$PY" "${S}/jarvis_dashboard_push.py" || push_rc=$?
  if (( push_rc == 0 )); then
    # 611: AI 使用量のいまの値を /ai-usage へ写す（失敗しても push 本体は成功扱い）
    limited 300 "$PY" "${S}/jarvis_ai_usage_snapshot.py" --push >/dev/null || echo "# ai_usage_snapshot exit=$? (continue)"
  else
    echo "# dashboard_push exit=${push_rc} (点検へ進む)"
  fi
  # アイテム649: AI のトークン消費（直近8日を日ごとに入れ直す・数とメタ情報だけ）。KPI ボード 9枚目。push の成否に関係なく動かし、失敗しても runner は止めない
  PATH="${ORCA_BIN_DIR}:${PATH}" limited 900 "$PY" "${S}/jarvis_ai_token_kpi.py" --push >/dev/null || echo "# ai_token_kpi exit=$? (continue)"
  # Phase L: 814 と 815 の点検は別々（814 Q6=A 2026-12-26）。問題時だけ #ops（失敗しても push 本体は成功扱い）
  if [[ "${JARVIS_UI_CYCLE_DISABLE:-}" != "1" ]]; then
    limited 600 "$PY" "${S}/jarvis_ui_cycle_814.py" --post --push-rc "$push_rc" --current-log "$LOG" || echo "# ui_cycle_814 exit=$? (continue)"
    limited 600 "$PY" "${S}/jarvis_ui_cycle_814_815.py" --agent 815 --post --push-rc "$push_rc" || echo "# ui_cycle_815 exit=$? (continue)"
  fi
}

if [[ "$MODE" == dry ]]; then
  echo "dashboard_push_runner: --dry-run（何も動かさない・ログも作らない）"
  echo "  env: ${ENV_FILE}（${ENV_STATE}・値は出さない）"
  echo "  python: ${PY}"
  echo "  log: ${LOG}"
  echo "  Vpass の画面: $(vpass_screen)"
  exec 3>&1
  steps
  exit 0
fi

mkdir -p "$LOG_DIR"
{
  echo "# start $(date '+%Y-%m-%d %H:%M:%S %z')"
  [[ "$ENV_STATE" != 読めない* ]] || echo "# env: ${ENV_STATE}"
  steps
  echo "# end exit=${push_rc}"
} >>"$LOG" 2>&1
exit "$push_rc"
