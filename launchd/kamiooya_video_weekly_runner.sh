#!/bin/zsh
# 神大家 講座動画の取込 — Mac 本線の launchd ランナー（毎日 12:00。日曜は週次フル、月〜土は新着レッスンだけ）。
# 字幕→Whisper→差分登録→Notta差し替え→誤記候補（AI 使用料ゼロ）。
#
# 何をする: scripts/kamiooya_video_weekly.py を1回呼ぶ（既定の引数は --post＝結果を #ops へ件数だけ通知）。
#   中身の手順（字幕取得・Whisper・登録・Notta 差し替え・誤記候補・レポート）は Python 側の先頭コメントが正本。
#   スリープで止まらないように caffeinate -i で包む（caffeinate が無い環境ではそのまま起動）。
#   ffmpeg は jarvis_westudy_whisper_fallback.py が venv の imageio-ffmpeg から用意する（Homebrew なし）。
# 画面: 字幕取得だけ WeStudy に Selenium（Chrome）でログインするが、既定で画面なし（--headless=new）。
#   ProgramCode/alfred_python/westudy_lesson_pages.py の create_driver(headless=True)。画面を出すのは
#   jarvis_westudy_course_vtt_batch.py を手で --show 付きで呼んだ時だけで、このランナーからは出さない。
#   画面操作・ロック解除は使わない＝ログイン後のバックグラウンドなら画面ロック中でも動く
#   （ログアウト中は launchd の GUI セッションが無いので動かない）。
# 秘密: WeStudy のログイン・Supabase・Slack などの鍵は秘密の .env から環境変数として読む。値も読込時の出力も
#   ログに出さない。.env が無くても止まらない（Python 側が足りない鍵で失敗をレポートに出す）。
# 出力: 状態・ログ・last_run.json は Python 側の状態フォルダ（.jarvis_state/kamiooya_video_weekly/）、
#   週次レポートは OneDrive、通知は #ops（--post の時）。
# いつ動く: 毎日 12:00（scripts/install_kamiooya_video_weekly_launchd.sh が作る plist
#   com.matsunoma.jarvis.kamiooya-video-weekly から、引数なしで呼ばれる）。
# ログ: ~/Library/Logs/kamiooya_video_weekly/launchd.out.log / launchd.err.log
#
# 要る設定（どれも省略時は従来どおりの動き）:
#   KAMIOOYA_VIDEO_WEEKLY_DISABLE=1       何もせず "disabled" を出して 0 で終わる（環境変数で渡す。.env より先に見る）
#   JARVIS_PRIVATE_ENV_FILE               秘密の .env（既定: <リポ>/.env.jarvis_private）。無くても止まらない
#   KAMIOOYA_VIDEO_WEEKLY_PYTHON          使う Python。無ければ JARVIS_PYTHON（従来の名前）、
#                                         それも無ければ $HOME/selenium_env/venv/bin/python。.env 側に書いても効く
#   KAMIOOYA_VIDEO_WEEKLY_CAFFEINATE=0    caffeinate で包まない（既定 1＝あれば包む）
#   KAMIOOYA_VIDEO_WEEKLY_RUNNER_DRY_RUN=1  Python を起動せず、呼ぶコマンドだけ表示して 0 で終わる
#   見本: config/kamiooya_video_weekly_runner.example.env
#
# 引数: 渡すと既定の --post の代わりにそれを Python へ渡す（launchd は引数なし＝従来どおり --post）。
#
# 手で動かす:
#   KAMIOOYA_VIDEO_WEEKLY_RUNNER_DRY_RUN=1 launchd/kamiooya_video_weekly_runner.sh   # 設定の確かめだけ（何も呼ばない）
#   launchd/kamiooya_video_weekly_runner.sh --dry-run                                # 登録せず・通知もしない
#   launchd/kamiooya_video_weekly_runner.sh --mode daily --dry-run                   # 平日の動きを試す
#   launchd/kamiooya_video_weekly_runner.sh                                          # 本番と同じ
# テスト: scripts/tests/test_kamiooya_video_weekly_runner.py
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"
[[ "${KAMIOOYA_VIDEO_WEEKLY_DISABLE:-0}" == "1" ]] && { echo "disabled"; exit 0; }
export PATH="$HOME/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"

ENV_FILE="${JARVIS_PRIVATE_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}"
ENV_STATE="無し（読まずに続ける）"
if [[ -f "$ENV_FILE" ]]; then
  emulate -R sh -c "set -a; . '${ENV_FILE}'; set +a" >/dev/null 2>&1 || true
  ENV_STATE="読込済み・値は出さない"
fi

die() { echo "kamiooya_video_weekly_runner: $*" >&2; exit 1; }

PY="${KAMIOOYA_VIDEO_WEEKLY_PYTHON:-${JARVIS_PYTHON:-${HOME}/selenium_env/venv/bin/python}}"
SCRIPT="${REPO_DIR}/scripts/kamiooya_video_weekly.py"
if (( $# )); then ARGS=("$@"); else ARGS=(--post); fi
CMD=("$PY" "$SCRIPT" "${ARGS[@]}")

case "${KAMIOOYA_VIDEO_WEEKLY_CAFFEINATE:-1}" in
  1) if command -v caffeinate >/dev/null 2>&1; then CMD=(caffeinate -i "${CMD[@]}"); fi ;;
  0) ;;
  *) die "KAMIOOYA_VIDEO_WEEKLY_CAFFEINATE は 0 か 1: ${KAMIOOYA_VIDEO_WEEKLY_CAFFEINATE}" ;;
esac

if [[ "${KAMIOOYA_VIDEO_WEEKLY_RUNNER_DRY_RUN:-}" == "1" ]]; then
  echo "kamiooya_video_weekly_runner: dry-run（Python は起動しない）"
  echo "  env: ${ENV_FILE}（${ENV_STATE}）"
  echo "  cmd: ${CMD[*]}"
  exit 0
fi

command -v "$PY" >/dev/null 2>&1 || die "Python が見つからない: ${PY}（KAMIOOYA_VIDEO_WEEKLY_PYTHON か JARVIS_PYTHON で指定）"

exec "${CMD[@]}"
