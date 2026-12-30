#!/bin/zsh
# 614 年間特典ウォッチ 月次（Olive 月次メール取込 → Zaim 概算 → 保存・月印 → 画面反映 → Slack 短報）の launchd ランナー。
#
# 何をする: scripts/jarvis_card_benefit_monthly.py --force を 1 回動かし、結果をログに残す。
#   取込済み（成功）の取得元は取り直さない。工程・月印・再試行の決まりは Python 側の先頭コメントが正本。
#   ★引数なしの実行は本番（state・画面を更新し、失敗は Slack #ops へ出る）。確かめるだけなら --check。
# いつ動く: 毎月 28 日 09:50（launchd/install_card_benefit_monthly_launchd.sh が作る plist
#   com.matsunoma.jarvis.card-benefit-monthly）と、28 日以降で今月まだ終わっていない時の朝の取りこぼし
#   （scripts/jarvis_morning_mac_refresh.py）。どちらも引数なしで呼ぶ。
# 画面: 使わない。メールは Orca の CLI（orca gmail）、Zaim は取込済みの CSV、画面反映と Slack は API なので、
#   Selenium もブラウザも起動しない（既定の Python が selenium_env にあるのは Jarvis 共通の置き場だから）。
#   Orca アプリが起動していてメールのアカウントがつながっていることは要る。
#
# 前提: Zaim の取込（週次の CSV と .jarvis_state/zaim_learn_csv_index.json）が先に済んでいること。
# 要る設定（どれも省略時は従来どおり。見本: config/card_benefit_monthly_runner.example.env）:
#   JARVIS_PRIVATE_ENV_FILE          秘密の .env（既定: <リポ>/.env.jarvis_private）。無くても止まらない
#   JARVIS_PYTHON_MAC                使う Python（既定: $HOME/selenium_env/venv/bin/python）。.env に書いても効く
#   JARVIS_CARD_BENEFIT_LOG_DIR      run_*.log の置き場（既定: $HOME/Library/Logs/jarvis_card_benefit）
#                                    600 の見張り（jarvis_600_red_alert_precheck.py）は既定の場所だけを見る
#   JARVIS_STATE_DIR                 state の置き場（既定: <リポ>/.jarvis_state）
#   CARD_BENEFIT_GMAIL_ACCOUNT       読むメールのアカウント（既定: orca gmail の既定）
#   ORCA_CLI_COMMAND                 orca の場所（既定: PATH → Orca.app の中）
# 秘密の読み方: 秘密の .env を source して環境変数で子へ渡す。値はログにも画面にも出さない。使う名前:
#   JARVIS_SUPABASE_URL・JARVIS_SUPABASE_SERVICE_ROLE_KEY（画面反映）／
#   SLACK_WEBHOOK_AI_TEAM_OPS（失敗の知らせ。無ければ SLACK_WEBHOOK_AI_TEAM_REPORT）
#
# 停止（.env.jarvis_private に書く）: JARVIS_CARD_BENEFIT_DISABLE=1
#   短報だけ止める: JARVIS_CARD_BENEFIT_SLACK_REPORT_DISABLE=1 ／ 614 を全部止める: JARVIS_614_GLOBAL_STOP=1
#
# 使い方:
#   launchd/card_benefit_monthly_runner.sh --check   # 設定の確かめだけ（通信・送信・更新・ログ書き込みなし）。足りなければ終了コード 1
#   launchd/card_benefit_monthly_runner.sh           # 本番と同じ
# 終了コード: 本番は Python が失敗しても 0（従来どおり）。成否はログ末尾の「# end exit=N」で見る。
# テスト: scripts/tests/test_card_benefit_monthly_runner.py
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"
SCRIPT="${REPO_DIR}/scripts/jarvis_card_benefit_monthly.py"

MODE=run
case "${1:-}" in
  "") ;;
  --check) MODE=check ;;
  *) echo "card_benefit_monthly_runner: 知らない引数: $1（使えるのは --check だけ）" >&2; exit 2 ;;
esac

export PYTHONUNBUFFERED=1
ENV_FILE="${JARVIS_PRIVATE_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}"
ENV_STATE="無し"
if [[ -f "$ENV_FILE" ]]; then
  ENV_STATE="読込済み"
  # zsh のエラー文には値の切れ端が混ざるので、文は出さず「読めない行がある」とだけ残す
  [[ -z "$( (source "$ENV_FILE") 2>&1 >/dev/null || true )" ]] || ENV_STATE="読めない行がある（引用符を確認）"
  set +e
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE" >/dev/null 2>&1
  set +a
  set -e
fi

PY="${JARVIS_PYTHON_MAC:-${HOME}/selenium_env/venv/bin/python}"
LOG_DIR="${JARVIS_CARD_BENEFIT_LOG_DIR:-${HOME}/Library/Logs/jarvis_card_benefit}"

if [[ "$MODE" == check ]]; then
  ng=0
  echo "card_benefit_monthly_runner: --check（通信・送信・更新はしない）"
  if [[ "$ENV_STATE" == "読込済み" ]]; then mark=OK; else mark=NG; ng=1; fi
  echo "- ${mark} 秘密の .env: ${ENV_FILE}（${ENV_STATE}・値は出さない）"
  echo "- OK ログ: ${LOG_DIR}"
  if [[ -x "$PY" ]]; then
    echo "- OK Python: ${PY}"
    "$PY" "$SCRIPT" --check || ng=1
  else
    echo "- NG Python が無い: ${PY}（JARVIS_PYTHON_MAC で指定）"
    ng=1
  fi
  exit $ng
fi

mkdir -p "$LOG_DIR"
LOG="${LOG_DIR}/run_$(date +%Y%m%d_%H%M%S).log"

{
  echo "# start $(date '+%Y-%m-%d %H:%M:%S %z')"
  [[ "$ENV_STATE" != 読めない* ]] || echo "# env: ${ENV_STATE}"
  set +e
  "$PY" -u "$SCRIPT" --force
  rc=$?
  set -e
  echo "# end exit=${rc}"
} >>"$LOG" 2>&1
