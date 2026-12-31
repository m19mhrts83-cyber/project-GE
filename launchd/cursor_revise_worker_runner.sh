#!/bin/zsh
# 画面（Nody・ダッシュボード）から積まれた「Mac の Cursor で直す・聞く」のキューを 45 秒ごとに拾う launchd ランナー。
#
# 何をする: 下の WORKERS を上から順に 1 回ずつ動かす（どれが失敗しても次へ進み、ランナーは 0 で終わる。従来どおり）。
#   1. jarvis_triage_cursor_revise_worker.py   トリアージの下書き見直しキュー → Cursor で書き直し
#   2. jarvis_draft_revise_worker.py           Nody「下書きを直す」のまとめて直す（声のダメ出し → Cursor で書き直し）
#   3. jarvis_card_cursor_ask_worker.py        タスク／ウォッチ「聞く」の Mac キュー
#   4. jarvis_ops_fail_local_worker.py         Ops Fail のローカル修復キュー（Cloud 上限時の受け皿）
#   5. jarvis_openchat_recover_worker.py       オプチャ静かな失敗の既知レシピ復旧
#   どれも Supabase のキューを読み、queued が無ければ「queued=0」と 1 行出して終わる。
#   AI は Cursor Agent CLI（定額）だけを使う。従量課金の AI API は使わない。
#   ★引数なしの実行は本番（キューの行を書き換え、Cursor で書き直す）。確かめるだけなら --check。
# いつ動く: 45 秒ごと＋ログイン時（launchd/install_cursor_revise_worker_launchd.sh が作る plist
#   com.matsunoma.jarvis.cursor-revise-worker から、zsh -lc 経由・引数なしで呼ばれる）。
#   出力は plist の StandardOutPath／StandardErrorPath（既定 $HOME/Library/Logs/jarvis_night_triage/cursor_revise.{out,err}.log）。
#   このランナー自身はログファイルを書かない（ログの置き場を作るだけ）。
# 画面: 使わない。Selenium・ブラウザ・GUI は起動しない（既定の Python が selenium_env にあるのは Jarvis 共通の置き場だから）。
#   Cursor Agent CLI は -p（非対話）で動き、ログインの token は macOS のログインキーチェーンにある。
#   そのため「Mac にログインしている（画面ロック中でもよい）」ことが前提。ログアウト中・別ユーザーでは Cursor の工程だけ失敗する。
#   キーチェーンを使う以上、ログインなしの完全な画面なし（SSH だけ・ログアウト中）にはできない（2027-01-01 確認）。
#   5 のオプチャ復旧は LINE の QR が要る時、待たずに status=error を書いて終わる（画面は開かない）。
#
# 要る設定（どれも省略時は従来どおり。見本: config/cursor_revise_worker_runner.example.env）:
#   JARVIS_PRIVATE_ENV_FILE       秘密の .env（既定: <リポ>/.env.jarvis_private）。無ければ何も動かさず終了コード 1（従来どおり）
#   JARVIS_PYTHON_MAC             使う Python（既定: $HOME/selenium_env/venv/bin/python）。.env に書いても効く
#   JARVIS_NIGHT_TRIAGE_LOG_DIR   launchd のログ置き場（既定: $HOME/Library/Logs/jarvis_night_triage）。無ければ作る
# 秘密の読み方: 秘密の .env を source して環境変数で子へ渡す。値はログにも画面にも出さない。
#   必ず要る名前は下の REQUIRED_ENV（Supabase の URL と鍵）。Cursor の token は .env ではなくキーチェーン。
#   空白を含む値は引用符で囲む（囲まないと、その行だけ読めない。読めない行があっても止まらず、値の切れ端も出さない）。
#
# 使い方:
#   launchd/cursor_revise_worker_runner.sh --check     # 設定の確かめだけ（通信・送信・更新・Cursor 呼び出しなし）。足りなければ終了コード 1
#   launchd/cursor_revise_worker_runner.sh             # 本番と同じ
#   launchd/cursor_revise_worker_runner.sh --dry-run   # 引数は 5 本へそのまま渡す（従来どおり）。Supabase は読む。
#     ※ 3 の聞くワーカーは --dry-run でも止まった行の回収・失敗の自動再試行を書き込む（ワーカー側の既知の穴）
# 失敗時の見え方: 各ワーカーの失敗は cursor_revise.err.log に出て、次のワーカーへ進む。Supabase の鍵が無いと
#   「# JARVIS_SUPABASE_* 未設定」。Cursor が無い・未ログインだと各行が status=error になり画面に出る。
# テスト: scripts/tests/test_cursor_revise_worker_runner.py
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

WORKERS=(
  jarvis_triage_cursor_revise_worker.py
  jarvis_draft_revise_worker.py
  jarvis_card_cursor_ask_worker.py
  jarvis_ops_fail_local_worker.py
  jarvis_openchat_recover_worker.py
)
REQUIRED_ENV=(JARVIS_SUPABASE_URL JARVIS_SUPABASE_SERVICE_ROLE_KEY)

MODE=run
case "${1:-}" in
  --check)
    (( $# == 1 )) || { echo "cursor_revise_worker_runner: --check はほかの引数と一緒に使えない" >&2; exit 2; }
    MODE=check ;;
  -h|--help)
    sed -n '2,/^set -euo/p' "$0" | sed -e '$d' -e 's/^# \{0,1\}//'
    exit 0 ;;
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
LOG_DIR="${JARVIS_NIGHT_TRIAGE_LOG_DIR:-${HOME}/Library/Logs/jarvis_night_triage}"

# jarvis_night_triage.find_cursor_agent と同じ探し方（PATH → $HOME/.local/bin）
find_cursor_agent() {
  local name p
  for name in agent cursor-agent; do
    p="$(command -v "$name" 2>/dev/null || true)"
    [[ -n "$p" && -x "$p" ]] && { echo "$p"; return 0; }
  done
  for name in agent cursor-agent; do
    [[ -x "${HOME}/.local/bin/${name}" ]] && { echo "${HOME}/.local/bin/${name}"; return 0; }
  done
  return 1
}

if [[ "$MODE" == check ]]; then
  ng=0
  report() {  # report <0=OK> <文>
    if (( $1 == 0 )); then echo "  OK  $2"; else echo "  NG  $2"; ng=1; fi
  }
  echo "cursor_revise_worker_runner: --check（通信・送信・更新・Cursor 呼び出しはしない）"
  rc=0; [[ "$ENV_STATE" == "読込済み" ]] || rc=1
  report $rc "秘密の .env: ${ENV_FILE}（${ENV_STATE}・値は出さない）"
  for name in "${REQUIRED_ENV[@]}"; do
    rc=0; [[ -n "${(P)name:-}" ]] || rc=1
    report $rc "設定 ${name}: $( (( rc == 0 )) && echo あり || echo 未設定 )"
  done
  py_ok=0; [[ -x "$PY" ]] || py_ok=1
  report $py_ok "Python: ${PY}"
  if (( py_ok == 0 )); then
    rc=0; "$PY" -c 'import supabase' >/dev/null 2>&1 || rc=1
    report $rc "Python に supabase が入っている"
  fi
  agent="$(find_cursor_agent || true)"
  rc=0; [[ -n "$agent" ]] || rc=1
  report $rc "Cursor Agent CLI: ${agent:-見つからない（agent / cursor-agent）}（ログイン状態は見ない）"
  echo "  --  ログ置き場: ${LOG_DIR}（$([[ -d "$LOG_DIR" ]] && echo あり || echo '無い・本番の初回に作る')）"
  for w in "${WORKERS[@]}"; do
    rc=0; [[ -f "${REPO_DIR}/scripts/${w}" ]] || rc=1
    report $rc "工程: ${w}"
  done
  exit $ng
fi

if [[ "$ENV_STATE" == "無し" ]]; then
  echo "cursor_revise_worker_runner: 秘密の .env が無い: ${ENV_FILE}（JARVIS_PRIVATE_ENV_FILE で変えられる）" >&2
  exit 1
fi
[[ "$ENV_STATE" != 読めない* ]] || echo "# env: ${ENV_STATE}" >&2

mkdir -p "$LOG_DIR"
for w in "${WORKERS[@]}"; do
  "$PY" -u "${REPO_DIR}/scripts/${w}" "$@" || true
done
