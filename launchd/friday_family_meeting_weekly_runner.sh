#!/bin/zsh
# 家族会議・週次の launchd ランナー（715 家族会議週次係 / FRIDAY・実行時 AI なし）。
#
# 何をする: scripts/friday_family_meeting_weekly.py を1回呼び、受けた引数はそのまま本体へ渡す。
#   本体は Genspark（gsk コマンド）から当該週の家族会議を取り、議事録 MD を Drive へ保存し、
#   NotebookLM のノートへソース追加 → Studio で週次インフォを作り、Notion の当日ページへ挿入して
#   Slack（成功 #report／失敗 #ops・要手当て #ai-hub）へ短報を出す。前週ページの複製は松野さん担当。
# いつ動く: 日曜 21:30 本番（引数なし）と月曜 07:00 再試行（--retry。完了済みなら何もしない）。
#   launchd/install_friday_family_meeting_weekly_launchd.sh が作る plist
#   com.matsunoma.friday.family-meeting-weekly（-retry）から呼ばれる（呼び方は変わらない）。
# 画面: Selenium は使わない（venv の名前に selenium とあるだけ）。ブラウザを使うのは NotebookLM の2工程
#   （scripts/jarvis_notebooklm_add_source.py・jarvis_notebooklm_studio_run.py）で、Playwright が
#   Google Chrome を既定で画面なし（headless）で開く。NOTEBOOKLM_BROWSER_DISPLAY=offscreen|headed で変えられる。
#   ログインは専用プロファイル（config/notebooklm_studio.yaml の profile_dir）に残った物だけに頼り、
#   切れていたら自動で入らずに失敗として止まる（やり直しは人が jarvis_notebooklm_mcp_login.py --profile studio --headed）。
#   Keychain・AppleScript・前面の窓は使わない。
#
# 要る設定（どれも省略時は従来どおり。見本: config/friday_family_meeting_weekly_runner.example.env）:
#   JARVIS_ENV_FILE                   秘密・設定の .env（既定: <リポ>/.env.jarvis_private。JARVIS_PRIVATE_ENV_FILE でも可）。
#                                     無くても止めない（本体が足りない物を失敗として知らせる）
#   JARVIS_PYTHON / JARVIS_PYTHON_MAC 使う Python（この順に見る。既定: $HOME/selenium_env/venv/bin/python）。
#                                     PyYAML と playwright が要るので PATH の python3 には落とさない。無ければ 127
#   FRIDAY_FAMILY_MEETING_LOG_DIR     ログ置き場（既定: $HOME/Library/Logs/friday_family_meeting_weekly）
#   FRIDAY_FAMILY_MEETING_PATH        子に渡す PATH を丸ごと差し替える（既定: $HOME/.local/bin:$HOME/.genspark-tool-cli/bin:
#                                     /usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin。gsk が $HOME/.local/bin にある前提）
#   .env に書いた物も効く（JARVIS_ENV_FILE だけは環境変数で渡す）。
#   本体がそのまま読む物: config/notion_family_coaching.yaml（Notion の親ページ・automation.*）・
#     config/notebooklm_studio.yaml（ノート・Drive の根・プロファイル）・NOTEBOOKLM_DRIVE_ROOT・
#     FRIDAY_FAMILY_MEETING_WEEKLY_DISABLE=1（止める）・FRIDAY_FAMILY_MEETING_FORMAT_DISABLE=1。
#     記録 <リポ>/.jarvis_state/friday_family_meeting_weekly.json は --retry が読むので場所は変えない
# 秘密の読み方: .env を sh の書き方で読み（set -a）、環境変数で子へ渡す。要る名前は NOTION_API_TOKEN（NOTION_TOKEN でも可）・
#   GSK_API_KEY・SLACK_WEBHOOK_AI_TEAM_REPORT / _OPS / _HUB。NotebookLM はメール・パスワードを使わずプロファイルのログインだけ。
#   値はログにも画面にも出さない。読めない行があっても止まらず、エラー文（値の切れ端が混ざる）は出さずに
#   「読めない行がある」とだけ残す（以前は env_source.err.log にエラー文を書いていた）。
#
# 使い方:
#   launchd/friday_family_meeting_weekly_runner.sh --check     # 設定の確かめだけ（通信・送信・ブラウザ・記録の書き込みなし）。足りなければ 1
#   launchd/friday_family_meeting_weekly_runner.sh --dry-run   # 本体の --dry-run（Genspark と Notion を読むだけ。NotebookLM・
#                                                              #   Notion 挿入・Slack・記録はしない。議事録の下書きは /tmp に置く＝手元だけ）
#   launchd/friday_family_meeting_weekly_runner.sh             # 本番と同じ（日曜 21:30）
#   launchd/friday_family_meeting_weekly_runner.sh --retry     # 月曜 07:00 と同じ
#   launchd/friday_family_meeting_weekly_runner.sh --date YYYY-MM-DD [--meeting-id ID] …  # 本体の引数はそのまま渡る
#   launchd/friday_family_meeting_weekly_runner.sh --help      # この説明
# 出力: ログ <ログ置き場>/run_YYYYMMDD_HHMMSS.log（1回1本・消さない）。launchd 自身の out/err は install の plist が決める。
#   --dry-run の時はログの場所を画面にも出す（ログには会議の題名・要約が入るので公開の場所へ貼らない）。
# 失敗時の見え方: 本体の終了コードをそのまま返す（0=済み・今週は会議なし・止めてある／1=失敗。本体が #ops 等へ出す／
#   2=引数の誤り）。ログの最後に「# end exit=<コード>」。失敗は記録に残り、月曜 07:00 の --retry でもう一度走る。
#   Python が見つからない時は 127（本体が動かないので Slack は出ない。ログにだけ残る）。まず --check を見る。
# テスト: scripts/tests/test_friday_family_meeting_weekly_runner.py（偽の Python で動かす。通信・送信・ブラウザなし）
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

WEEKLY="${REPO_DIR}/scripts/friday_family_meeting_weekly.py"

MODE=run
case "${1:-}" in
  --check)
    (( $# == 1 )) || { echo "friday_family_meeting_weekly_runner: --check はほかの引数と一緒に使えない" >&2; exit 2; }
    MODE=check ;;
  -h|--help)
    sed -n '2,/^set -euo/p' "$0" | sed -e '$d' -e 's/^# \{0,1\}//'
    exit 0 ;;
esac
DRY_RUN=0
(( ${@[(Ie)--dry-run]} == 0 )) || DRY_RUN=1

# 以前と同じ順: PATH を決めてから .env を読む（.env に FRIDAY_FAMILY_MEETING_PATH があれば後で差し替える）
DEFAULT_PATH="${HOME}/.local/bin:${HOME}/.genspark-tool-cli/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export PATH="${FRIDAY_FAMILY_MEETING_PATH:-$DEFAULT_PATH}"
export PYTHONUNBUFFERED=1

ENV_FILE="${JARVIS_ENV_FILE:-${JARVIS_PRIVATE_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}}"
ENV_STATE="無し"
if [[ -f "$ENV_FILE" ]]; then
  ENV_STATE="読込済み"
  # エラー文には値の切れ端が混ざるので、文は出さず「読めない行がある」とだけ残す
  [[ -z "$( (emulate -R sh -c 'set -a; . "$ENV_FILE"; set +a') 2>&1 >/dev/null || true )" ]] \
    || ENV_STATE="読めない行がある（引用符を確認）"
  emulate -R sh -c 'set -a; . "$ENV_FILE"; set +a' >/dev/null 2>&1 || true
fi
[[ -z "${FRIDAY_FAMILY_MEETING_PATH:-}" ]] || export PATH="$FRIDAY_FAMILY_MEETING_PATH"

PY="${JARVIS_PYTHON:-${JARVIS_PYTHON_MAC:-${HOME}/selenium_env/venv/bin/python}}"
LOG_DIR="${FRIDAY_FAMILY_MEETING_LOG_DIR:-${HOME}/Library/Logs/friday_family_meeting_weekly}"

if [[ "$MODE" == check ]]; then
  ng=0
  report() {  # report <0=OK> <文>
    if (( $1 == 0 )); then echo "  OK  $2"; else echo "  NG  $2"; ng=1; fi
  }
  echo "friday_family_meeting_weekly_runner: --check（通信・送信・ブラウザ・記録の書き込みはしない）"
  rc=0; [[ "$ENV_STATE" == "読込済み" ]] || rc=1
  report $rc "秘密の .env: ${ENV_FILE}（${ENV_STATE}・値は出さない）"
  rc=0; [[ -n "${NOTION_API_TOKEN:-}${NOTION_TOKEN:-}" ]] || rc=1
  report $rc "設定 NOTION_API_TOKEN（または NOTION_TOKEN）: $( (( rc == 0 )) && echo あり || echo 未設定 )"
  rc=0; [[ -n "${GSK_API_KEY:-}" ]] || rc=1
  report $rc "設定 GSK_API_KEY: $( (( rc == 0 )) && echo あり || echo 未設定 )"
  rc=0; command -v gsk >/dev/null 2>&1 || rc=1
  report $rc "gsk コマンドが PATH にある（Genspark の会議を取る）"
  rc=0; [[ -x "$PY" ]] || rc=1
  report $rc "Python: ${PY}$( (( rc == 0 )) || echo '（無い。JARVIS_PYTHON を確認）' )"
  rc=0; [[ -f "$WEEKLY" ]] || rc=1
  report $rc "本体: ${WEEKLY#${REPO_DIR}/}"
  if [[ -x "$PY" && -f "$WEEKLY" ]]; then
    cfg_rc=0
    cfg="$("$PY" -u "$WEEKLY" --check-config 2>&1)" || cfg_rc=$?
    report $cfg_rc "本体の --check-config（終了コード ${cfg_rc}。秘密は有無だけ・ブラウザは開かない）"
    print -r -- "$cfg" | sed 's/^/      /'
  fi
  echo "  --  ログ置き場: ${LOG_DIR}（$([[ -d "$LOG_DIR" ]] && echo あり || echo '無い・初回に作る')）"
  echo "  --  ブラウザの出し方: ${NOTEBOOKLM_BROWSER_DISPLAY:-headless（既定）}"
  exit $ng
fi

mkdir -p "$LOG_DIR"
LOG="${LOG_DIR}/run_$(date +%Y%m%d_%H%M%S).log"
rc=0
{
  echo "# start $(date '+%Y-%m-%d %H:%M:%S %z') args=$*"
  [[ "$ENV_STATE" == "読込済み" ]] || echo "# env: ${ENV_FILE} は${ENV_STATE}（値は出さない）"
  if [[ ! -x "$PY" ]]; then
    echo "# python: ${PY} が無い（JARVIS_PYTHON を確認）"
    rc=127
  else
    "$PY" -u "$WEEKLY" "$@" || rc=$?
  fi
  echo "# end exit=${rc}"
} >>"$LOG" 2>&1
(( DRY_RUN == 0 )) || echo "ログ: ${LOG}"
exit "$rc"
