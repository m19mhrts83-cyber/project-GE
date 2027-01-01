#!/bin/zsh
# 513 需給・ペルソナ材料係の launchd ランナー（平日8:30・実行時 AI なし）。
#
# 何をする: scripts/jarvis_demand_persona_trial_513.py run --trigger schedule を1回呼ぶ。
#   需給ノート（☆Real_Estate_Pick の *_S3.md）と案件の台帳（Supabase の kurashift_re_deals を select だけ）を読み、
#   前回より欠け・未反映が増えた日だけ Slack #report、読めない日は #ops へ出す（判定と送信は Python 側）。
#   取込と台帳への反映は launchd/bucho_inbox_poll_runner.sh（15分ごと）の仕事。ここではしない。
# いつ動く: 平日 8:30。scripts/install_demand_persona_513_launchd.sh が作る plist
#   com.matsunoma.jarvis.demand-persona-513 から引数なしで呼ばれる（その plist は登録し直さない限り変わらない）。
# 画面: 使わない。Selenium・ブラウザ・GUI は起動しない（既定の Python が selenium_env にあるのは Jarvis 共通の置き場だから）。
#   読むのはローカルのファイルと Supabase の HTTP、送るのは Slack の Webhook だけなので、画面ロック中・画面なしでも動く
#   （2027-01-01 に --check と --dry-run を画面を使わずに通して確かめた。ノートの置き場は Mac のローカルにある前提）。
#
# 要る設定（どれも省略時は従来どおり。見本: config/demand_persona_513_runner.example.env）:
#   JARVIS_PRIVATE_ENV_FILE             秘密の .env（既定: <リポ>/.env.jarvis_private）。無ければ何も動かさず終了コード 1
#   JARVIS_PYTHON / JARVIS_PYTHON_MAC   使う Python（この順に見る。既定: $HOME/selenium_env/venv/bin/python。
#                                        無ければ PATH の python3 を使い、ログにそう残す）。.env に書いても効く
#   JARVIS_DEMAND_PERSONA_513_LOG_DIR   ログ置き場（既定: $HOME/Library/Logs/jarvis_demand_persona_513）
#   DEMAND_PERSONA_513_LOG_KEEP_DAYS    ログを残す日数（既定: 14）
#   DEMAND_PERSONA_513_DRY_RUN=1        送らず、前回の値（baseline.json）も書き換えない（引数 --dry-run と同じ）
#   JARVIS_DEMAND_PERSONA_513_DISABLE=1 何もしない（ログに1行だけ残して 0 で終わる）
#   Python 側がそのまま読む物: KURASHIFT_PICK_DIR / JARVIS_OBSIDIAN_VAULT（ノートの置き場）、
#     DEMAND513_STATE_DIR（記録の置き場。既定 $HOME/.jarvis_state/513）
# 秘密の読み方: 秘密の .env を sh の書き方で読み（set -a）、環境変数で子へ渡す。値はログにも画面にも出さない。
#   要る名前は下の REQUIRED_ENV（Supabase の URL と鍵、Slack #report と #ops の Webhook）。
#   足りない名前はログに名前だけ残し、本体はそのまま動かす（Supabase が無ければ本体が failed にして #ops へ出す。
#   #ops の Webhook も無いと Slack には出ないので、ログと終了コード 1 だけが手がかりになる）。
#   空白を含む値は引用符で囲む（囲まないと、その行は読めない。止まらないが値の切れ端も出さず「読めない行がある」とだけ残す）。
#
# 使い方:
#   launchd/demand_persona_513_runner.sh --check     # 設定の確かめだけ（通信・送信・記録の書き込みなし）。足りなければ終了コード 1
#   launchd/demand_persona_513_runner.sh --dry-run   # ノートと台帳を読む（select だけ）。Slack へは送らず、前回の値も変えない。
#                                                    # 記録の置き場には runs/・latest.json・daily_log.jsonl を書く
#   launchd/demand_persona_513_runner.sh             # 本番と同じ（増えた時だけ #report、失敗は #ops）
#   launchd/demand_persona_513_runner.sh --help      # この説明
# 出力: ログ <ログ置き場>/run_YYYYMMDD.log に追記（古い物は残す日数を過ぎたら消す）。本体の記録は DEMAND513_STATE_DIR。
# 失敗時の見え方: 本体の終了コードをそのまま返す（failed は 1）。#ops に「点検できなかった」が出る。
#   .env が無い時はログと標準エラー（plist の launchd.err.log）に「秘密の .env が無い」。
# テスト: scripts/tests/test_demand_persona_513_runner.py（偽の Python で動かす。送信・本番の書き込みなし）
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

TRIAL="${REPO_DIR}/scripts/jarvis_demand_persona_trial_513.py"
HELPERS=(jarvis_kurashift_obsidian_pick_sync.py jarvis_slack_webhook_post.py)
REQUIRED_ENV=(JARVIS_SUPABASE_URL JARVIS_SUPABASE_SERVICE_ROLE_KEY SLACK_WEBHOOK_AI_TEAM_REPORT SLACK_WEBHOOK_AI_TEAM_OPS)

MODE=run
case "${1:-}" in
  "") ;;
  --check|--dry-run)
    (( $# == 1 )) || { echo "demand_persona_513_runner: $1 はほかの引数と一緒に使えない" >&2; exit 2; }
    MODE="${1#--}" ;;
  -h|--help)
    sed -n '2,/^set -euo/p' "$0" | sed -e '$d' -e 's/^# \{0,1\}//'
    exit 0 ;;
  *)
    echo "demand_persona_513_runner: 知らない引数: $1（--check / --dry-run / --help）" >&2
    exit 2 ;;
esac

ENV_FILE="${JARVIS_PRIVATE_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}"
ENV_STATE="無し"
if [[ -f "$ENV_FILE" ]]; then
  ENV_STATE="読込済み"
  # エラー文には値の切れ端が混ざるので、文は出さず「読めない行がある」とだけ残す
  [[ -z "$( (emulate -R sh -c 'set -a; . "$ENV_FILE"; set +a') 2>&1 >/dev/null || true )" ]] \
    || ENV_STATE="読めない行がある（引用符を確認）"
  emulate -R sh -c 'set -a; . "$ENV_FILE"; set +a' >/dev/null 2>&1 || true
fi
export PATH="$HOME/bin:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"

PY="${JARVIS_PYTHON:-${JARVIS_PYTHON_MAC:-${HOME}/selenium_env/venv/bin/python}}"
PY_NOTE=""
if [[ ! -x "$PY" ]]; then
  PY_NOTE="${PY} が無いので PATH の python3 を使う"
  PY="$(command -v python3 || true)"
fi
LOG_DIR="${JARVIS_DEMAND_PERSONA_513_LOG_DIR:-${HOME}/Library/Logs/jarvis_demand_persona_513}"
KEEP_DAYS="${DEMAND_PERSONA_513_LOG_KEEP_DAYS:-14}"
[[ "$KEEP_DAYS" == <-> ]] || { echo "demand_persona_513_runner: DEMAND_PERSONA_513_LOG_KEEP_DAYS は日数（整数）: ${KEEP_DAYS}" >&2; exit 2; }
STATE_DIR="${DEMAND513_STATE_DIR:-${HOME}/.jarvis_state/513}"
DISABLED=0; [[ "${JARVIS_DEMAND_PERSONA_513_DISABLE:-0}" == "1" ]] && DISABLED=1

if [[ "$MODE" == check ]]; then
  ng=0
  report() {  # report <0=OK> <文>
    if (( $1 == 0 )); then echo "  OK  $2"; else echo "  NG  $2"; ng=1; fi
  }
  echo "demand_persona_513_runner: --check（通信・送信・記録の書き込みはしない）"
  (( DISABLED == 0 )) || echo "  --  JARVIS_DEMAND_PERSONA_513_DISABLE=1（本番は何もしない）"
  rc=0; [[ "$ENV_STATE" == "読込済み" ]] || rc=1
  report $rc "秘密の .env: ${ENV_FILE}（${ENV_STATE}・値は出さない）"
  for name in "${REQUIRED_ENV[@]}"; do
    rc=0; [[ -n "${(P)name:-}" ]] || rc=1
    report $rc "設定 ${name}: $( (( rc == 0 )) && echo あり || echo 未設定 )"
  done
  # 設定の Python が無く python3 に落ちた時も NG（本番は動くが、入れる物が揃っている保証が無い）
  rc=0; [[ -z "$PY_NOTE" && -n "$PY" && -x "$PY" ]] || rc=1
  report $rc "Python: ${PY:-見つからない}${PY_NOTE:+（${PY_NOTE}）}"
  if [[ -n "$PY" && -x "$PY" ]]; then
    rc=0; "$PY" -c 'import supabase, yaml' >/dev/null 2>&1 || rc=1
    report $rc "Python に supabase と yaml が入っている"
    # ノートの置き場は本体と同じ決め方（KURASHIFT_PICK_DIR → JARVIS_OBSIDIAN_VAULT → 既定）を本体の関数で出す
    pick_dir="$(cd "${REPO_DIR}/scripts" && "$PY" -c \
      'import jarvis_kurashift_obsidian_pick_sync as p; print(p.default_pick_dir())' 2>/dev/null || true)"
    if [[ -n "$pick_dir" && -d "$pick_dir" ]]; then
      notes=("$pick_dir"/*_S3.md(N))
      rc=0; (( ${#notes} > 0 )) || rc=1
      report $rc "需給ノートの置き場: ${pick_dir}（*_S3.md ${#notes}件）"
    else
      report 1 "需給ノートの置き場: ${pick_dir:-決められない}（無い。KURASHIFT_PICK_DIR か JARVIS_OBSIDIAN_VAULT を確認）"
    fi
  fi
  for f in "$TRIAL" "${HELPERS[@]/#/${REPO_DIR}/scripts/}"; do
    rc=0; [[ -f "$f" ]] || rc=1
    report $rc "工程: ${f#${REPO_DIR}/}"
  done
  echo "  --  記録の置き場: ${STATE_DIR}（$([[ -f "${STATE_DIR}/baseline.json" ]] && echo '前回の値あり' || echo '前回の値なし・本番の初回は覚えるだけで送らない')）"
  echo "  --  ログ置き場: ${LOG_DIR}（$([[ -d "$LOG_DIR" ]] && echo あり || echo '無い・初回に作る')・${KEEP_DAYS}日残す）"
  exit $ng
fi

ARGS=(run --trigger schedule)
[[ "$MODE" == dry-run || "${DEMAND_PERSONA_513_DRY_RUN:-}" == "1" ]] && ARGS+=(--dry-run)
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/run_$(date +%Y%m%d).log"
rc=0
stop_msg=""
[[ "$ENV_STATE" != "無し" ]] || stop_msg="513: 秘密の .env が無い: ${ENV_FILE}（JARVIS_PRIVATE_ENV_FILE で変えられる）。何も動かさず終了コード 1"
{
  echo "======== $(date '+%Y-%m-%d %H:%M:%S') ========"
  if (( DISABLED )); then
    echo "513: disabled（ランナーで止めた）"
  elif [[ "$ENV_STATE" == "無し" ]]; then
    echo "$stop_msg"
    rc=1
  else
    [[ "$ENV_STATE" == "読込済み" ]] || echo "# env: ${ENV_STATE}"
    missing=()
    for name in "${REQUIRED_ENV[@]}"; do [[ -n "${(P)name:-}" ]] || missing+=("$name"); done
    (( ${#missing} == 0 )) || echo "# env: 未設定 ${missing[*]}（値ではなく名前だけ）"
    [[ -z "$PY_NOTE" ]] || echo "# python: ${PY_NOTE}"
    [[ " ${ARGS[*]} " != *" --dry-run "* ]] || echo "# dry-run: Slack へ送らない・前回の値は変えない"
    "$PY" -u "$TRIAL" "${ARGS[@]}" || rc=$?
  fi
} >>"$LOG" 2>&1
(( DISABLED )) || [[ -z "$stop_msg" ]] || echo "$stop_msg" >&2
find "$LOG_DIR" -name 'run_*.log' -mtime "+${KEEP_DAYS}" -delete 2>/dev/null || true
[[ "$MODE" != dry-run ]] || echo "ログ: ${LOG}"
exit "$rc"
