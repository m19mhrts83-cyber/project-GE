#!/bin/zsh
# 部長ボックス（Drive の受信箱）を 15 分ごとに見て、同じ帯の同期をまとめて動かす launchd ランナー。
#
# 何をする: 下の STEPS を上から順に 1 回ずつ動かす。
#   1. jarvis_bucho_inbox_poll.py --push   受信箱の MD を読み、Todoist・Slack 定型報告・311・アプリ開発・S9 候補へ反映 → 画面へ push
#   2. jarvis_kurashift_vendor_marks_apply.py    業者開拓・管理会社開拓の印（Supabase の記録表）→ YAML と業者表（AI なし）
#   3. jarvis_kurashift_obsidian_pick_sync.py    需給ノート（Obsidian）→ 台帳
#   4. jarvis_app_dev_todoist_sync.py            [Grok開発] カード → Todoist のアプリ開発
#   5. jarvis_todoist_calendar_sync.py           due＋@cal ⇄ Google カレンダー（完了・ラベル外しは予定を削除）
#   6. jarvis_todoist_webhook_handle.py          Todoist の完了・コメント → ホーム外し・表示の学習
#   7. jarvis_watch_todoist_sync.py              ホームの要フォロー ⇄ Todoist 受信箱（watch_id で重複よけ）
#   1 が失敗したら 2 以降は飛ばして、その終了コードで終わる。2 以降の失敗は次へ進む（従来どおり）。
#   ★引数なしの実行は本番（Todoist・Slack・カレンダー・台帳を実際に更新する）。確かめるだけなら --check。
# いつ動く: 900 秒ごと＋ログイン時（launchd/install_bucho_inbox_poll_launchd.sh が作る plist
#   com.matsunoma.jarvis.bucho-inbox-poll から引数なしで呼ばれる）。画面ロック解除の直後にも
#   scripts/jarvis_screen_unlock_catchup.py が呼ぶ（スリープ明けの追いつき。解除しないと動かない訳ではない）。
# 画面: 使わない。7 本とも API と手元のファイルだけで、画面ロック中でも動く。既定の Python が selenium_env に
#   あるのは Jarvis 共通の置き場だからで、Selenium もブラウザも起動しない（--headless の指定も要らない）。
#   Google の token が切れた時の再認可だけはブラウザが要る（この実行の中では開かない。別に手で行う）。
#
# 要る設定（どれも省略時は従来どおり。見本: config/bucho_inbox_poll_runner.example.env）:
#   JARVIS_PRIVATE_ENV_FILE          秘密の .env（既定: <リポ>/.env.jarvis_private）。無くても止まらない
#   JARVIS_PYTHON_MAC                使う Python（既定: $HOME/selenium_env/venv/bin/python）。.env に書いても効く
#   JARVIS_GROK_BRIDGE_ROOT          部長ボックスの親フォルダ（既定: config/kurashift_grok_bridge_folders.yaml の local_root）
#   BUCHO_INBOX_POLL_LOG_DIR         ログ置き場（既定: $HOME/Library/Logs/jarvis_bucho_bridge）
#   BUCHO_INBOX_POLL_LOG_KEEP_DAYS   inbox_poll_*.log を残す日数（既定: 14）
# 秘密の読み方: 秘密の .env を source して環境変数で子へ渡す。値はログにも画面にも出さない。
#   必ず要る名前は下の REQUIRED_ENV（TODOIST_API_TOKEN・Supabase の URL と鍵）。Slack・Google の token は各スクリプトの先頭を参照。
#   空白を含む値は引用符で囲む（囲まないと、その行だけ読めない）。
#
# 使い方:
#   launchd/bucho_inbox_poll_runner.sh --check   # 設定の確かめだけ（通信・送信・更新・ログ書き込みなし）。足りなければ終了コード 1
#   launchd/bucho_inbox_poll_runner.sh           # 本番と同じ
# 止め方（工程ごと・.env.jarvis_private に書く）: docs/運用コマンド一覧.md の「部長ボックスの15分ランナー」
# テスト: scripts/tests/test_bucho_inbox_poll_runner.py
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

STEPS=(
  "jarvis_bucho_inbox_poll.py --push"
  "jarvis_kurashift_vendor_marks_apply.py --apply"
  "jarvis_kurashift_obsidian_pick_sync.py --apply"
  "jarvis_app_dev_todoist_sync.py --apply"
  "jarvis_todoist_calendar_sync.py --apply"
  "jarvis_todoist_webhook_handle.py"
  "jarvis_watch_todoist_sync.py --apply"
)
REQUIRED_ENV=(TODOIST_API_TOKEN JARVIS_SUPABASE_URL JARVIS_SUPABASE_SERVICE_ROLE_KEY)

MODE=run
case "${1:-}" in
  "") ;;
  --check) MODE=check ;;
  *) echo "bucho_inbox_poll_runner: 知らない引数: $1（使えるのは --check だけ）" >&2; exit 2 ;;
esac

ENV_FILE="${JARVIS_PRIVATE_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}"
ENV_STATE="無し"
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
LOG_DIR="${BUCHO_INBOX_POLL_LOG_DIR:-${HOME}/Library/Logs/jarvis_bucho_bridge}"
KEEP_DAYS="${BUCHO_INBOX_POLL_LOG_KEEP_DAYS:-14}"

if [[ "$MODE" == check ]]; then
  ng=0
  report() {  # report <0=OK> <文>
    if (( $1 == 0 )); then echo "  OK  $2"; else echo "  NG  $2"; ng=1; fi
  }
  echo "bucho_inbox_poll_runner: --check（通信・送信・更新はしない）"
  rc=0; [[ "$ENV_STATE" == "読込済み" ]] || rc=1
  report $rc "秘密の .env: ${ENV_FILE}（${ENV_STATE}・値は出さない）"
  for name in "${REQUIRED_ENV[@]}"; do
    rc=0; [[ -n "${(P)name:-}" ]] || rc=1
    report $rc "設定 ${name}: $( (( rc == 0 )) && echo あり || echo 未設定 )"
  done
  py_ok=0; [[ -x "$PY" ]] || py_ok=1
  report $py_ok "Python: ${PY}"
  rc=0; [[ "$KEEP_DAYS" == <-> ]] || rc=1
  report $rc "ログ: ${LOG_DIR}（${KEEP_DAYS} 日残す）"
  for step in "${STEPS[@]}"; do
    rc=0; [[ -f "${REPO_DIR}/scripts/${step%% *}" ]] || rc=1
    report $rc "工程: ${step}"
  done
  if (( py_ok == 0 )); then
    rc=0; "$PY" "${REPO_DIR}/scripts/jarvis_bucho_inbox_poll.py" --check || rc=1
    report $rc "部長ボックスの設定（上の行）"
  fi
  exit $ng
fi

mkdir -p "$LOG_DIR"
LOG="${LOG_DIR}/inbox_poll_$(date +%Y%m%d_%H%M%S).log"

run_step() {
  local -a words
  words=(${=1})
  "$PY" "${REPO_DIR}/scripts/${words[1]}" "${(@)words[2,-1]}"
}

{
  echo "# start $(date '+%Y-%m-%d %H:%M:%S %z')"
  [[ "$ENV_STATE" != 読めない* ]] || echo "# env: ${ENV_STATE}"
  poll_rc=0
  run_step "${STEPS[1]}" || poll_rc=$?
  if (( poll_rc != 0 )); then
    echo "# end exit=${poll_rc}（1 本目が失敗。以降の工程は飛ばした）"
    exit "$poll_rc"
  fi
  for step in "${(@)STEPS[2,-1]}"; do
    run_step "$step" || echo "# ${step%% *} exit=$? (continue)"
  done
  echo "# end exit=0"
} >>"$LOG" 2>&1

# ログ肥大化防止: 既定 14 日超を削除
find "$LOG_DIR" -name 'inbox_poll_*.log' -mtime "+${KEEP_DAYS}" -delete 2>/dev/null || true
