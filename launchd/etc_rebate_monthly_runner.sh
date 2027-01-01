#!/bin/zsh
# ETC 平日朝夕・還元額の月次取得の launchd ランナー（毎月 20〜26日 09:30 JST・実行時 AI なし）。
#
# 何をする: scripts/jarvis_etc_rebate_fetch.py --apply --push を1回呼ぶ。
#   本体が smile-etc にログインして対象月の還元額を1件読み（サイト側は変えない）、etc_monthly.json に保存し、
#   ダッシュボードの /etc へ投影する（短報は失敗の時だけ）。窓外・取得済み・止めてある日は本体が何もせず 0 で終わる。
#   公式: 利用月の翌月20日付与 → 20〜26日に取りに行く（表示の遅れを吸収）。
# いつ動く: 毎月 20〜26日 09:30。launchd/install_etc_rebate_monthly_launchd.sh が作る plist
#   com.matsunoma.jarvis.etc-rebate-monthly から引数なしで呼ばれる。朝の取りこぼしは
#   scripts/jarvis_morning_mac_refresh.py も引数なしで呼ぶ（どちらも呼び方は変わらない）。
# 画面: 本体は Playwright の Chromium を画面なし（headless）で開く。Selenium・ログイン済みの Chrome・専用プロファイルは
#   使わないので、画面ロック中・画面なしでも動く。画面を見たい時だけ JARVIS_ETC_HEADLESS=0 か本体の --headed。
#   画面なしで動くことは scripts/tests/test_jarvis_etc_rebate_fetch.py の HeadlessLocalTests が
#   手元の偽サイト（127.0.0.1）で確かめる（実サイトにはつながない）。追加認証や画面の変更があると失敗で終わる。
#
# 要る設定（どれも省略時は従来どおり。見本: config/etc_rebate_monthly_runner.example.env）:
#   JARVIS_ENV_FILE                  秘密・設定の .env（既定: <リポ>/.env.jarvis_private。JARVIS_PRIVATE_ENV_FILE でも可）。
#                                    本体にも同じ場所を渡す。無くても止めない（本体は環境変数の ID・パスワードを見る）
#   JARVIS_PYTHON / JARVIS_PYTHON_MAC 使う Python（この順に見る。既定: $HOME/selenium_env/venv/bin/python。
#                                    無ければ PATH の python3 を使い、ログにそう残す）。.env に書いても効く。要る物は playwright
#   JARVIS_ETC_REBATE_LOG_DIR        ログ置き場（既定: $HOME/Library/Logs/jarvis_etc_rebate）
#   本体がそのまま読む物（config/jarvis_etc_rebate_fetch.example.env）: JARVIS_ETC_HEADLESS・待ち時間・画面の URL・
#     JARVIS_ETC_REBATE_AUTO_DISABLE=1（止める）・JARVIS_STATE_DIR（etc_monthly.json の置き場。--push と一緒には変えない）
# 秘密の読み方: .env を sh の書き方で読み（set -a）、環境変数で子へ渡す。本体も同じファイルを自分で読む（ID・パスワードは
#   ファイルが先）。要る名前は ETC_MILEAGE_ID と ETC_MILEAGE_WEB_PASSWORD。値はログにも画面にも出さない。
#   読めない行があっても止まらず、エラー文（値の切れ端が混ざる）は出さずに「読めない行がある」とだけ残す。
#
# 使い方:
#   launchd/etc_rebate_monthly_runner.sh --check     # 設定の確かめだけ（ログイン・通信・記録・送信なし）。足りなければ終了コード 1
#   launchd/etc_rebate_monthly_runner.sh --dry-run   # 本体の --dry-run（実際にログインして読むが、保存・push・短報はしない）
#   launchd/etc_rebate_monthly_runner.sh             # 本番と同じ（--apply --push）
#   launchd/etc_rebate_monthly_runner.sh --help      # この説明
# 出力: ログ <ログ置き場>/fetch_YYYYMMDD_HHMMSS.log（1回1本・消さない）。launchd 自身の out/err は install の plist が決める。
#   本体の記録は <JARVIS_STATE_DIR>/etc_monthly.json と 614_watch/runs.jsonl。
# 失敗時の見え方: 本体の終了コードをそのまま返す（0=取得済み・窓外・停止中・取得待ち／1=取得か保存に失敗／
#   2=ID・パスワードか設定の誤り）。ログの最後に「# end exit=<コード>」。--push の時は失敗を 614 の短報で出す。
#   Python が見つからない時は 127。まず --check、次に本体の --check-config を見る。
# テスト: scripts/tests/test_etc_rebate_monthly_runner.py（偽の Python で動かす。ログイン・通信・送信なし）
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

FETCH="${REPO_DIR}/scripts/jarvis_etc_rebate_fetch.py"
REQUIRED_ENV=(ETC_MILEAGE_ID ETC_MILEAGE_WEB_PASSWORD)

MODE=run
case "${1:-}" in
  "") ;;
  --check|--dry-run)
    (( $# == 1 )) || { echo "etc_rebate_monthly_runner: $1 はほかの引数と一緒に使えない" >&2; exit 2; }
    MODE="${1#--}" ;;
  -h|--help)
    sed -n '2,/^set -euo/p' "$0" | sed -e '$d' -e 's/^# \{0,1\}//'
    exit 0 ;;
  *)
    echo "etc_rebate_monthly_runner: 知らない引数: $1（--check / --dry-run / --help）" >&2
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
export JARVIS_ENV_FILE="$ENV_FILE"  # 本体が読む場所をランナーと揃える
export PYTHONUNBUFFERED=1

PY="${JARVIS_PYTHON:-${JARVIS_PYTHON_MAC:-${HOME}/selenium_env/venv/bin/python}}"
PY_NOTE=""
if [[ ! -x "$PY" ]]; then
  PY_NOTE="${PY} が無いので PATH の python3 を使う"
  PY="$(command -v python3 || true)"
fi
LOG_DIR="${JARVIS_ETC_REBATE_LOG_DIR:-${HOME}/Library/Logs/jarvis_etc_rebate}"

if [[ "$MODE" == check ]]; then
  ng=0
  report() {  # report <0=OK> <文>
    if (( $1 == 0 )); then echo "  OK  $2"; else echo "  NG  $2"; ng=1; fi
  }
  echo "etc_rebate_monthly_runner: --check（ログイン・通信・記録・送信はしない）"
  rc=0; [[ "$ENV_STATE" == "読込済み" ]] || rc=1
  report $rc "秘密の .env: ${ENV_FILE}（${ENV_STATE}・値は出さない）"
  for name in "${REQUIRED_ENV[@]}"; do
    rc=0; [[ -n "${(P)name:-}" ]] || rc=1
    report $rc "設定 ${name}: $( (( rc == 0 )) && echo あり || echo 未設定 )"
  done
  # 設定の Python が無く python3 に落ちた時も NG（本番は動くかもしれないが、playwright が揃っている保証が無い）
  rc=0; [[ -z "$PY_NOTE" && -n "$PY" && -x "$PY" ]] || rc=1
  report $rc "Python: ${PY:-見つからない}${PY_NOTE:+（${PY_NOTE}）}"
  rc=0; [[ -f "$FETCH" ]] || rc=1
  report $rc "本体: ${FETCH#${REPO_DIR}/}"
  if [[ -n "$PY" && -x "$PY" ]]; then
    rc=0; "$PY" -c 'import playwright.sync_api' >/dev/null 2>&1 || rc=1
    report $rc "Python に playwright が入っている"
    if (( rc == 0 )); then
      # Chromium の置き場だけ聞く（ブラウザは起動しない）
      chromium="$("$PY" -c 'from playwright.sync_api import sync_playwright
with sync_playwright() as p: print(p.chromium.executable_path)' 2>/dev/null || true)"
      rc=0; [[ -n "$chromium" && -e "$chromium" ]] || rc=1
      report $rc "Playwright の Chromium: $( (( rc == 0 )) && echo あり || echo '無い（python -m playwright install chromium）' )"
    fi
    if [[ -f "$FETCH" ]]; then
      cfg_rc=0
      cfg="$("$PY" -u "$FETCH" --check-config 2>&1)" || cfg_rc=$?
      report $cfg_rc "本体の --check-config（終了コード ${cfg_rc}。秘密は有無だけ）"
      print -r -- "$cfg" | sed 's/^/      /'
    fi
  fi
  echo "  --  ログ置き場: ${LOG_DIR}（$([[ -d "$LOG_DIR" ]] && echo あり || echo '無い・初回に作る')）"
  exit $ng
fi

ARGS=(--apply --push)
[[ "$MODE" != dry-run ]] || ARGS=(--dry-run)
mkdir -p "$LOG_DIR"
LOG="${LOG_DIR}/fetch_$(date +%Y%m%d_%H%M%S).log"
rc=0
{
  echo "# start $(date '+%Y-%m-%d %H:%M:%S %z')"
  [[ "$ENV_STATE" == "読込済み" ]] || echo "# env: ${ENV_FILE} は${ENV_STATE}（値は出さない）"
  [[ -z "$PY_NOTE" ]] || echo "# python: ${PY_NOTE}"
  [[ "$MODE" != dry-run ]] || echo "# dry-run: ログインして読むだけ。保存・push・短報はしない"
  if [[ -z "$PY" ]]; then
    echo "# python: 見つからない（JARVIS_PYTHON を確認）"
    rc=127
  else
    "$PY" -u "$FETCH" "${ARGS[@]}" || rc=$?
  fi
  echo "# end exit=${rc}"
} >>"$LOG" 2>&1
[[ "$MODE" != dry-run ]] || echo "ログ: ${LOG}"
exit "$rc"
