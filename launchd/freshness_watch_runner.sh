#!/bin/zsh
# 315 鮮度監視＋315-B 停止・空回り監視＋611 使用量の写しと見張りの launchd ランナー（1 日 2 回・08:20／18:20）。
#
# 何をする: 次の4本を順に1回ずつ呼ぶ（AI なし）。どれかが落ちても残りは回す。
#   1. scripts/jarvis_freshness_watch.py --post   315 鮮度監視。古くなった／回復したときだけ #ops
#   2. scripts/jarvis_stall_watch_315b.py --post  315-B 停止・空回り監視（0=成功 2=部分成功 1=失敗。
#      結果は .jarvis_state/stall_watch_315b.json とダッシュボード）
#   3. scripts/jarvis_ai_usage_snapshot.py --push 611 AI 使用量のいまの値をダッシュボード（/ai-usage）へ写す
#   4. scripts/jarvis_ai_usage_watch.py --post    611 使用量の見張り（#ai-hub・owner_decisions surface=ai_usage_watch）
#   終了コードは 1 と 2 だけで決める（1 が 0 なら 2 の値）。3・4 の失敗は stderr に1行出して監視の結果は変えない。
# 画面: ブラウザ（Selenium など）は使わない。Slack Webhook・Supabase の API と、各 AI の CLI・
#   ログインキーチェーンを読むだけ＝画面なし（ログイン後のバックグラウンド）で動く。
#   Cursor の Chrome 取得（scripts/jarvis_cursor_usage_fetch.py）はここから呼ばず、その保存結果を読むだけ。
#   キーチェーンはログイン中なら画面ロック中でも読める（ログアウト中は 3 の一部が「取得失敗」になる）。
# 入力: 秘密の .env（Slack Webhook・Supabase など。Python 側が環境変数として読む）、config/freshness_slo.yaml。
# いつ動く: 毎日 08:20・18:20（scripts/install_freshness_watch_launchd.sh が作る plist
#   com.matsunoma.jarvis.freshness-watch から、引数なしで呼ばれる）。
# ログ: ~/Library/Logs/jarvis_freshness_watch/launchd.out.log / launchd.err.log、4 は下の AI_USAGE_LOG_DIR/watch.log
# 正本: docs/AIエージェントチーム/300_品質・タスク運用管理室/315_連携健全性点検係/、611_リソース制約要約係/TASK.md
#
# 要る設定（どれも省略時は従来どおりの動き）:
#   JARVIS_PRIVATE_ENV_FILE            秘密の .env（既定: <リポ>/.env.jarvis_private）。無くても止まらない。
#                                      値も読込時の出力もログに出さない
#   FRESHNESS_WATCH_PYTHON             使う Python。無ければ JARVIS_PYTHON（従来の名前）、
#                                      それも無ければ $HOME/selenium_env/venv/bin/python。.env 側に書いても効く
#   FRESHNESS_WATCH_AI_USAGE_LOG_DIR   4 のログの置き場（既定: $HOME/Library/Logs/jarvis_ai_usage）
#   FRESHNESS_WATCH_RUNNER_DRY_RUN=1   Python を起動せず、呼ぶコマンドだけ表示して 0 で終わる
#   見本: config/freshness_watch_runner.example.env
#   PATH は launchd 向けに $HOME/bin（gh の置き場）と Homebrew を入れて固定する（従来どおり）。
#
# 手で動かす:
#   FRESHNESS_WATCH_RUNNER_DRY_RUN=1 launchd/freshness_watch_runner.sh   # 設定の確かめだけ（何も呼ばない）
#   launchd/freshness_watch_runner.sh                                     # 本番と同じ（Slack へ出る）
#   投稿せず中身だけ見るときは各 Python を --dry-run で直接呼ぶ（docs/運用コマンド一覧.md の 315 の節）
# テスト: scripts/tests/test_freshness_watch_runner.py
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"
# gh は ~/bin にある（launchd の PATH には入らない）
export PATH="$HOME/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"

ENV_FILE="${JARVIS_PRIVATE_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}"
ENV_STATE="無し（読まずに続ける）"
if [[ -f "$ENV_FILE" ]]; then
  emulate -R sh -c "set -a; . '${ENV_FILE}'; set +a" >/dev/null 2>&1 || true
  ENV_STATE="読込済み・値は出さない"
fi

die() { echo "freshness_watch_runner: $*" >&2; exit 1; }

PY="${FRESHNESS_WATCH_PYTHON:-${JARVIS_PYTHON:-${HOME}/selenium_env/venv/bin/python}}"
LOG_DIR="${FRESHNESS_WATCH_AI_USAGE_LOG_DIR:-${HOME}/Library/Logs/jarvis_ai_usage}"
S="${REPO_DIR}/scripts"

if [[ "${FRESHNESS_WATCH_RUNNER_DRY_RUN:-}" == "1" ]]; then
  echo "freshness_watch_runner: dry-run（Python は起動しない）"
  echo "  env: ${ENV_FILE}（${ENV_STATE}）"
  echo "  cmd: ${PY} ${S}/jarvis_freshness_watch.py --post"
  echo "  cmd: ${PY} ${S}/jarvis_stall_watch_315b.py --post"
  echo "  cmd: ${PY} ${S}/jarvis_ai_usage_snapshot.py --push"
  echo "  cmd: ${PY} ${S}/jarvis_ai_usage_watch.py --post >> ${LOG_DIR}/watch.log"
  exit 0
fi

command -v "$PY" >/dev/null 2>&1 || die "Python が見つからない: ${PY}（FRESHNESS_WATCH_PYTHON か JARVIS_PYTHON で指定）"

rc=0
"$PY" "$S/jarvis_freshness_watch.py" --post || rc=$?
"$PY" "$S/jarvis_stall_watch_315b.py" --post || { r=$?; [ "$rc" -eq 0 ] && rc=$r; }
# 3・4 は失敗しても監視の結果は変えない（ログは残す・黙らせない）
"$PY" "$S/jarvis_ai_usage_snapshot.py" --push >/dev/null || echo "# ai_usage_snapshot exit=$? (continue)" >&2
mkdir -p "$LOG_DIR"
"$PY" "$S/jarvis_ai_usage_watch.py" --post >>"$LOG_DIR/watch.log" 2>&1 \
  || echo "# ai_usage_watch exit=$? (continue・${LOG_DIR}/watch.log)" >&2
exit "$rc"
