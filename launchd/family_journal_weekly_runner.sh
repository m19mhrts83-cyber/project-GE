#!/bin/zsh
# 家族 Journal 週次 → Notion の launchd ランナー（日曜 08:00 JST ＋ Mac 起動時 RunAtLoad ＋ 朝の取りこぼし・実行時 AI なし）。
#
# 何をする: scripts/jarvis_family_journal_weekly.py --pull --apply --auto を1回呼ぶ。
#   本体が OGD で Drive から ★Journal を vault へ取り込み（--pull。jarvis_obsidian_ogd_pull.py）、
#   金締（土〜金）の7日分を要約して Notion の「Journal週次」ページを作る／更新する。
#   日曜 08:00 より前・その週を 08:00 以降に成功済み・止めてある時は本体が何もせず 0 で終わる（--auto）。
# いつ動く: 日曜 08:00 と Mac 起動時。launchd/install_family_journal_weekly_launchd.sh が作る plist
#   com.matsunoma.jarvis.family-journal-weekly から引数なしで呼ばれる。朝の取りこぼしは
#   scripts/jarvis_morning_mac_refresh.py も引数なしで呼ぶ（どちらも呼び方は変わらない）。
# 画面: 使わない。Selenium・ブラウザ・Keychain・ログイン済みの Chrome は要らない（venv の名前に selenium とあるだけ）。
#   通信は Notion API（urllib）と OGD・Google Drive API（requests）だけなので、画面ロック中・画面なしでも動く。
#
# 要る設定（どれも省略時は従来どおり。見本: config/family_journal_weekly_runner.example.env）:
#   JARVIS_ENV_FILE                   秘密・設定の .env（既定: <リポ>/.env.jarvis_private。JARVIS_PRIVATE_ENV_FILE でも可）。
#                                     無くても止めない（本体は環境変数の NOTION_API_TOKEN を見る）
#   JARVIS_PYTHON / JARVIS_PYTHON_MAC 使う Python（この順に見る。既定: $HOME/selenium_env/venv/bin/python。
#                                     無ければ PATH の python3 を使い、ログにそう残す）。.env に書いても効く。
#                                     本体の --pull も同じ Python を使う。要る物は PyYAML と requests
#   JARVIS_FAMILY_JOURNAL_LOG_DIR     ログ置き場（既定: $HOME/Library/Logs/jarvis_family_journal）
#   本体がそのまま読む物: JARVIS_OBSIDIAN_VAULT（vault。既定 $HOME/Documents/500_Obsidian_r1。--pull の取込先も同じ）・
#     JARVIS_FAMILY_JOURNAL_WEEKLY_DISABLE=1（止める）。Notion の親ページは config/notion_family_coaching.yaml。
#     記録 <リポ>/.jarvis_state/family_journal_weekly.json は朝の取りこぼしも読むので場所は変えない
# 秘密の読み方: .env を sh の書き方で読み（set -a）、環境変数で子へ渡す。要る名前は NOTION_API_TOKEN。
#   --pull は vault の .obsidian/plugins/google-drive-sync/data.json の refreshToken を取込側が読む（ファイル。Keychain ではない）。
#   値はログにも画面にも出さない。読めない行があっても止まらず、エラー文（値の切れ端が混ざる）は出さずに
#   「読めない行がある」とだけ残す。
#
# 使い方:
#   launchd/family_journal_weekly_runner.sh --check     # 設定の確かめだけ（通信・取込・Notion・記録の書き込みなし）。足りなければ 1
#   launchd/family_journal_weekly_runner.sh --dry-run   # 本体の --dry-run（手元の Journal を読んで要約を作るだけ。
#                                                       #   取込・Notion・記録はしない。要約の頭はログに出る＝手元だけ）
#   launchd/family_journal_weekly_runner.sh             # 本番と同じ（--pull --apply --auto）
#   launchd/family_journal_weekly_runner.sh --help      # この説明
#   その週をもう一度出し直す時は本体を直接: python scripts/jarvis_family_journal_weekly.py --pull --apply --force
# 出力: ログ <ログ置き場>/weekly_YYYYMMDD_HHMMSS.log（1回1本・消さない）。launchd 自身の out/err は install の plist が、
#   朝の取りこぼしの out/err は jarvis_morning_mac_refresh.py が決める（同じ既定の置き場）。
#   本体の記録は <リポ>/.jarvis_state/family_journal_weekly.json、反映先は Notion の Journal週次 ページ。
# 失敗時の見え方: 本体の終了コードをそのまま返す（0=反映済み・スキップ／1=Notion への反映に失敗／
#   2=NOTION_API_TOKEN か親ページの設定が無い）。ログの最後に「# end exit=<コード>」。失敗は記録に last_ok=false と残り、
#   次の Mac 起動や朝の取りこぼしでもう一度走る。短報（Slack 等）は出さない。Python が見つからない時は 127。
#   まず --check を見る。
# テスト: scripts/tests/test_family_journal_weekly_runner.py（偽の Python で動かす。通信・取込・Notion・送信なし）
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

WEEKLY="${REPO_DIR}/scripts/jarvis_family_journal_weekly.py"
REQUIRED_ENV=(NOTION_API_TOKEN)

MODE=run
case "${1:-}" in
  "") ;;
  --check|--dry-run)
    (( $# == 1 )) || { echo "family_journal_weekly_runner: $1 はほかの引数と一緒に使えない" >&2; exit 2; }
    MODE="${1#--}" ;;
  -h|--help)
    sed -n '2,/^set -euo/p' "$0" | sed -e '$d' -e 's/^# \{0,1\}//'
    exit 0 ;;
  *)
    echo "family_journal_weekly_runner: 知らない引数: $1（--check / --dry-run / --help）" >&2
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
[[ -z "$PY" ]] || export JARVIS_PYTHON="$PY"  # 本体の --pull も同じ Python で取込を呼ぶ
LOG_DIR="${JARVIS_FAMILY_JOURNAL_LOG_DIR:-${HOME}/Library/Logs/jarvis_family_journal}"

if [[ "$MODE" == check ]]; then
  ng=0
  report() {  # report <0=OK> <文>
    if (( $1 == 0 )); then echo "  OK  $2"; else echo "  NG  $2"; ng=1; fi
  }
  echo "family_journal_weekly_runner: --check（通信・取込・Notion・記録の書き込みはしない）"
  rc=0; [[ "$ENV_STATE" == "読込済み" ]] || rc=1
  report $rc "秘密の .env: ${ENV_FILE}（${ENV_STATE}・値は出さない）"
  for name in "${REQUIRED_ENV[@]}"; do
    rc=0; [[ -n "${(P)name:-}" ]] || rc=1
    report $rc "設定 ${name}: $( (( rc == 0 )) && echo あり || echo 未設定 )"
  done
  # 設定の Python が無く python3 に落ちた時も NG（本番は動くかもしれないが、PyYAML・requests が揃っている保証が無い）
  rc=0; [[ -z "$PY_NOTE" && -n "$PY" && -x "$PY" ]] || rc=1
  report $rc "Python: ${PY:-見つからない}${PY_NOTE:+（${PY_NOTE}）}"
  rc=0; [[ -f "$WEEKLY" ]] || rc=1
  report $rc "本体: ${WEEKLY#${REPO_DIR}/}"
  if [[ -n "$PY" && -x "$PY" ]]; then
    rc=0; "$PY" -c 'import yaml' >/dev/null 2>&1 || rc=1
    report $rc "Python に PyYAML が入っている（Notion の親ページの設定を読む）"
    rc=0; "$PY" -c 'import requests' >/dev/null 2>&1 || rc=1
    report $rc "Python に requests が入っている（--pull の取込）"
    if [[ -f "$WEEKLY" ]]; then
      cfg_rc=0
      cfg="$("$PY" -u "$WEEKLY" --check-config 2>&1)" || cfg_rc=$?
      report $cfg_rc "本体の --check-config（終了コード ${cfg_rc}。秘密は有無だけ）"
      print -r -- "$cfg" | sed 's/^/      /'
    fi
  fi
  echo "  --  ログ置き場: ${LOG_DIR}（$([[ -d "$LOG_DIR" ]] && echo あり || echo '無い・初回に作る')）"
  exit $ng
fi

ARGS=(--pull --apply --auto)
[[ "$MODE" != dry-run ]] || ARGS=(--dry-run)
mkdir -p "$LOG_DIR"
LOG="${LOG_DIR}/weekly_$(date +%Y%m%d_%H%M%S).log"
rc=0
{
  echo "# start $(date '+%Y-%m-%d %H:%M:%S %z')"
  [[ "$ENV_STATE" == "読込済み" ]] || echo "# env: ${ENV_FILE} は${ENV_STATE}（値は出さない）"
  [[ -z "$PY_NOTE" ]] || echo "# python: ${PY_NOTE}"
  [[ "$MODE" != dry-run ]] || echo "# dry-run: 手元の Journal を読んで要約を作るだけ。取込・Notion・記録はしない"
  if [[ -z "$PY" ]]; then
    echo "# python: 見つからない（JARVIS_PYTHON を確認）"
    rc=127
  else
    "$PY" -u "$WEEKLY" "${ARGS[@]}" || rc=$?
  fi
  echo "# end exit=${rc}"
} >>"$LOG" 2>&1
[[ "$MODE" != dry-run ]] || echo "ログ: ${LOG}"
exit "$rc"
