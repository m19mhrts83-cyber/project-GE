#!/bin/zsh
# グルコン: ★Journal 神大家抜粋 → Supabase + 提出期限ウォッチ更新 + watch push（毎日 08:25 JST・実行時 AI なし）。
#
# 何をする: 次の3つを順に1回ずつ呼ぶ。
#   1. scripts/jarvis_glucon_journal_sync.py --days <日数>   Obsidian ★Journal の神大家関連の抜粋を
#      jarvis-dashboard（Supabase）の glucon_journal_days へ upsert
#   2. scripts/jarvis_glucon_report_check.py --mark-checked  提出期限ウォッチを <リポ>/.jarvis_state/glucon_report.json へ
#      （推定日程は Supabase の glucon_schedule にも残す）
#   3. scripts/jarvis_dashboard_push.py --watch-only         ウォッチを Dashboard へ（失敗しても止めない）
#   1 か 2 が失敗したら、そこで止めて残りは呼ばない（従来どおり）。
# いつ動く: 毎日 08:25。launchd/install_glucon_journal_sync_launchd.sh が作る plist
#   com.matsunoma.jarvis.glucon-journal-sync から引数なしで呼ばれる（呼び方は変わらない）。
# 画面: 使わない。Selenium・ブラウザ・Keychain・ログイン済みの Chrome は要らない（venv の名前に selenium とあるだけ）。
#   通信は Supabase（HTTPS）だけ。Journal はローカルのファイルを読むだけなので、画面ロック中・画面なしでも動く。
#
# 要る設定（どれも省略時は従来どおり。見本: config/glucon_journal_sync_runner.example.env）:
#   JARVIS_ENV_FILE                   秘密・設定の .env（既定: <リポ>/.env.jarvis_private。JARVIS_PRIVATE_ENV_FILE でも可）。
#                                     無くても止めない（本体は環境変数の鍵を見る。無ければ本体が 2 で終わる）
#   JARVIS_PYTHON / JARVIS_PYTHON_MAC 使う Python（この順に見る。既定: $HOME/selenium_env/venv/bin/python。
#                                     無ければ PATH の python3 を使い、ログにそう残す）。.env に書いても効く。
#                                     要る物は PyYAML と supabase-py
#   JARVIS_GLUCON_LOG_DIR             ログ置き場（既定: $HOME/Library/Logs/jarvis_glucon）
#   JARVIS_GLUCON_JOURNAL_DAYS        1 で読む日数（既定: 90。1 以上の整数）
#   本体がそのまま読む物: JARVIS_LANES_OBSIDIAN_JOURNAL（Journal の場所。無ければ QUIET_EDGE_JOURNAL_DIR →
#     config/dashboard_lanes.yaml の obsidian_journal）・JARVIS_GLUCON_REPORT_DISABLE=1（2 を止める）。
#     記録 <リポ>/.jarvis_state/glucon_report.json は 3 と Dashboard が読むので場所は変えない
# 秘密の読み方: .env を sh の書き方で読み（set -a）、環境変数で子へ渡す。要る名前は JARVIS_SUPABASE_URL と
#   JARVIS_SUPABASE_SERVICE_ROLE_KEY（2 は日程が無い時に神大家側の SUPABASE_URL・SUPABASE_SERVICE_ROLE_KEY も見る）。
#   値はログにも画面にも出さない。読めない行があっても止まらず、エラー文（値の切れ端が混ざる）は出さずに
#   「読めない行がある」とだけ残す。
#
# 使い方:
#   launchd/glucon_journal_sync_runner.sh --check     # 設定の確かめだけ（通信・書き込みなし）。足りなければ 1
#   launchd/glucon_journal_sync_runner.sh --dry-run   # 1 の --dry-run だけ（Journal を読んで抜粋の頭を出す。
#                                                     #   Supabase・記録・push はしない。抜粋の頭はログに出る＝手元だけ）
#   launchd/glucon_journal_sync_runner.sh             # 本番と同じ（1→2→3）
#   launchd/glucon_journal_sync_runner.sh --help      # この説明
# 出力: ログ <ログ置き場>/journal_sync_YYYYMMDD_HHMMSS.log（1回1本・消さない）。launchd 自身の out/err は install の plist が決める。
# 失敗時の見え方: 最初に失敗した 1 か 2 の終了コードを返す（1 は 2=Journal の場所か鍵が無い・1=supabase-py が無い）。
#   3 の失敗は「# push exit=<コード>」と残して 0 のまま（従来どおり）。ログの最後に「# end exit=<コード>」
#   （以前は失敗時に残らず、成功時も常に 0 と書いていた）。短報（Slack 等）は出さない。Python が見つからない時は 127。
#   まず --check を見る。
# テスト: scripts/tests/test_glucon_journal_sync_runner.py（偽の Python で動かす。通信・書き込み・送信なし）
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

SYNC="${REPO_DIR}/scripts/jarvis_glucon_journal_sync.py"
REPORT="${REPO_DIR}/scripts/jarvis_glucon_report_check.py"
PUSH="${REPO_DIR}/scripts/jarvis_dashboard_push.py"
REQUIRED_ENV=(JARVIS_SUPABASE_URL JARVIS_SUPABASE_SERVICE_ROLE_KEY)

MODE=run
case "${1:-}" in
  "") ;;
  --check|--dry-run)
    (( $# == 1 )) || { echo "glucon_journal_sync_runner: $1 はほかの引数と一緒に使えない" >&2; exit 2; }
    MODE="${1#--}" ;;
  -h|--help)
    sed -n '2,/^set -euo/p' "$0" | sed -e '$d' -e 's/^# \{0,1\}//'
    exit 0 ;;
  *)
    echo "glucon_journal_sync_runner: 知らない引数: $1（--check / --dry-run / --help）" >&2
    exit 2 ;;
esac

ENV_FILE="${JARVIS_ENV_FILE:-${JARVIS_PRIVATE_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}}"
ENV_STATE="無し"
if [[ -f "$ENV_FILE" ]]; then
  ENV_STATE="読込済み"
  # エラー文には値の切れ端が混ざるので、文は出さず「読めない行がある」とだけ残す
  [[ -z "$( (emulate -R sh -c 'set -a; . "$ENV_FILE"; set +a') 2>&1 >/dev/null || true )" ]] \
    || ENV_STATE="読めない行がある（引用符を確認）"
  emulate -R sh -c 'set -a; . "$ENV_FILE"; set +a' >/dev/null 2>&1 || true
fi
export PYTHONUNBUFFERED=1

PY="${JARVIS_PYTHON:-${JARVIS_PYTHON_MAC:-${HOME}/selenium_env/venv/bin/python}}"
PY_NOTE=""
if [[ ! -x "$PY" ]]; then
  PY_NOTE="${PY} が無いので PATH の python3 を使う"
  PY="$(command -v python3 || true)"
fi
LOG_DIR="${JARVIS_GLUCON_LOG_DIR:-${HOME}/Library/Logs/jarvis_glucon}"
DAYS="${JARVIS_GLUCON_JOURNAL_DAYS:-90}"
DAYS_OK=1
[[ "$DAYS" == <1-> ]] || DAYS_OK=0

if [[ "$MODE" == check ]]; then
  ng=0
  report() {  # report <0=OK> <文>
    if (( $1 == 0 )); then echo "  OK  $2"; else echo "  NG  $2"; ng=1; fi
  }
  echo "glucon_journal_sync_runner: --check（通信・書き込みはしない）"
  rc=0; [[ "$ENV_STATE" == "読込済み" ]] || rc=1
  report $rc "秘密の .env: ${ENV_FILE}（${ENV_STATE}・値は出さない）"
  for name in "${REQUIRED_ENV[@]}"; do
    rc=0; [[ -n "${(P)name:-}" ]] || rc=1
    report $rc "設定 ${name}: $( (( rc == 0 )) && echo あり || echo 未設定 )"
  done
  # 設定の Python が無く python3 に落ちた時も NG（本番は動くかもしれないが、PyYAML・supabase-py が揃っている保証が無い）
  rc=0; [[ -z "$PY_NOTE" && -n "$PY" && -x "$PY" ]] || rc=1
  report $rc "Python: ${PY:-見つからない}${PY_NOTE:+（${PY_NOTE}）}"
  rc=$(( 1 - DAYS_OK ))
  report $rc "日数 JARVIS_GLUCON_JOURNAL_DAYS: ${DAYS}$( (( DAYS_OK )) || echo '（1 以上の整数にする）' )"
  for f in "$SYNC" "$REPORT" "$PUSH"; do
    rc=0; [[ -f "$f" ]] || rc=1
    report $rc "本体: ${f#${REPO_DIR}/}"
  done
  if [[ -n "$PY" && -x "$PY" ]]; then
    rc=0; "$PY" -c 'import yaml' >/dev/null 2>&1 || rc=1
    report $rc "Python に PyYAML が入っている（Journal の場所の設定を読む）"
    rc=0; "$PY" -c 'import supabase' >/dev/null 2>&1 || rc=1
    report $rc "Python に supabase-py が入っている（Supabase へ書く）"
    if [[ -f "$SYNC" ]] && (( DAYS_OK )); then
      cfg_rc=0
      cfg="$("$PY" -u "$SYNC" --check-config --days "$DAYS" 2>&1)" || cfg_rc=$?
      report $cfg_rc "本体の --check-config（終了コード ${cfg_rc}。秘密は有無だけ）"
      print -r -- "$cfg" | sed 's/^/      /'
    fi
  fi
  echo "  --  ログ置き場: ${LOG_DIR}（$([[ -d "$LOG_DIR" ]] && echo あり || echo '無い・初回に作る')）"
  exit $ng
fi

if (( ! DAYS_OK )); then
  echo "glucon_journal_sync_runner: JARVIS_GLUCON_JOURNAL_DAYS は 1 以上の整数にする（今: ${DAYS}）" >&2
  exit 2
fi

mkdir -p "$LOG_DIR"
LOG="${LOG_DIR}/journal_sync_$(date +%Y%m%d_%H%M%S).log"
rc=0
{
  echo "# start $(date '+%Y-%m-%d %H:%M:%S %z')"
  [[ "$ENV_STATE" == "読込済み" ]] || echo "# env: ${ENV_FILE} は${ENV_STATE}（値は出さない）"
  [[ -z "$PY_NOTE" ]] || echo "# python: ${PY_NOTE}"
  if [[ -z "$PY" ]]; then
    echo "# python: 見つからない（JARVIS_PYTHON を確認）"
    rc=127
  elif [[ "$MODE" == dry-run ]]; then
    echo "# dry-run: Journal を読んで抜粋の頭を出すだけ。Supabase・記録・push はしない"
    "$PY" -u "$SYNC" --dry-run --days "$DAYS" || rc=$?
    echo "# dry-run: 本番ではこの後 ${REPORT#${REPO_DIR}/} --mark-checked → ${PUSH#${REPO_DIR}/} --watch-only"
  else
    "$PY" -u "$SYNC" --days "$DAYS" || rc=$?
    if (( rc == 0 )); then
      "$PY" -u "$REPORT" --mark-checked || rc=$?
    fi
    if (( rc == 0 )); then
      push_rc=0
      "$PY" -u "$PUSH" --watch-only || push_rc=$?
      (( push_rc == 0 )) || echo "# push exit=${push_rc}（止めない）"
    fi
  fi
  echo "# end exit=${rc}"
} >>"$LOG" 2>&1
[[ "$MODE" != dry-run ]] || echo "ログ: ${LOG}"
exit "$rc"
