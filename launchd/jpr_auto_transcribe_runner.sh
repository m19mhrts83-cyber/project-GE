#!/bin/zsh
# Just Press Record 未文字起こしの自動処理 — Mac 本線の launchd ランナー（1時間ごと）。
# AI チャットは使わず Mac のローカル Whisper で起こす（従量課金なし）。
#
# 何をする: scripts/jarvis_jpr_auto_transcribe.py を1回呼ぶ。Python 側が Just Press Record の
#   iCloud フォルダ（$HOME/Library/Mobile Documents/iCloud~com~openplanetsoftware~just-press-record/Documents）
#   から、隣に *_文字起こし.md が無い .m4a を探し、scripts/jarvis_transcribe_m4a.py で起こす。
#   既定は 1 回 最大3件・録音（最終更新）から30分以上たったものだけ。
# 画面: ブラウザ（Selenium など）・画面操作・ロック解除は使わない。macOS の afconvert（WAV 化）と
#   ローカル Whisper（mlx-whisper、無ければ faster-whisper）、要約は定額 AI の CLI（jarvis_flat_ai.py）
#   を呼ぶだけ＝画面なし（ログイン後のバックグラウンド）で動く。iCloud の録音フォルダはログイン中なら
#   画面ロック中でも読める（ログアウト中は「録音フォルダが無い」で 1 を返して終わる）。
#   Python の既定パスの selenium_env は venv の名前だけで、Selenium は呼ばない。
# 入力: 秘密の .env（要約に使う定額 AI の設定など。Python 側が環境変数として読む）、上の録音フォルダ。
# 出力: 各 .m4a の隣の *_文字起こし.md、失敗の記録 .jarvis_state/jpr_auto_transcribe.json（同じファイルは
#   更新されるまで再試行しない）、標準出力・標準エラーに1件1行。
# いつ動く: 1時間ごと（launchd/install_jpr_auto_transcribe_launchd.sh が作る plist
#   com.matsunoma.jarvis.jpr-auto-transcribe から、引数なしで呼ばれる）。
# ログ: ~/Library/Logs/jarvis_jpr_auto_transcribe/launchd.out.log / launchd.err.log
# 正本: docs/運用コマンド一覧.md の Just Press Record の節、
#   docs/AIエージェントチーム/49_共通ルール_AI使用量と入力_20261024.md（R2）
#
# 要る設定（どれも省略時は従来どおりの動き）:
#   JARVIS_PRIVATE_ENV_FILE              秘密の .env（既定: <リポ>/.env.jarvis_private）。無くても止まらない
#                                        値も読込時の出力もログに出さない
#   JPR_AUTO_TRANSCRIBE_PYTHON           使う Python。無ければ JARVIS_PYTHON（従来の名前）、
#                                        それも無ければ $HOME/selenium_env/venv/bin/python。.env 側に書いても効く
#   JPR_AUTO_TRANSCRIBE_LIMIT            1 回に起こす上限（Python の --limit。既定 3）
#   JPR_AUTO_TRANSCRIBE_MIN_AGE_MIN      録音から何分たったら対象にするか（--min-age-min。既定 30）
#   JPR_AUTO_TRANSCRIBE_RUNNER_DRY_RUN=1 Python を起動せず、呼ぶコマンドだけ表示して 0 で終わる
#   見本: config/jpr_auto_transcribe_runner.example.env
#   Whisper のモデルは Python 側（JARVIS_TRANSCRIBE_MLX_MODEL / JARVIS_TRANSCRIBE_FW_MODEL）。
#
# 引数: 渡した引数はそのまま Python へ（--limit・--min-age-min を渡すと上の設定より後に付くので、そちらが効く）。
#
# 手で動かす:
#   JPR_AUTO_TRANSCRIBE_RUNNER_DRY_RUN=1 launchd/jpr_auto_transcribe_runner.sh   # 設定の確かめだけ（何も呼ばない）
#   launchd/jpr_auto_transcribe_runner.sh --dry-run                               # 対象の一覧だけ（起こさない）
#   launchd/jpr_auto_transcribe_runner.sh                                         # 本番と同じ
# テスト: scripts/tests/test_jpr_auto_transcribe_runner.py
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

ENV_FILE="${JARVIS_PRIVATE_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}"
ENV_STATE="無し（読まずに続ける）"
if [[ -f "$ENV_FILE" ]]; then
  emulate -R sh -c "set -a; . '${ENV_FILE}'; set +a" >/dev/null 2>&1 || true
  ENV_STATE="読込済み・値は出さない"
fi

die() { echo "jpr_auto_transcribe_runner: $*" >&2; exit 1; }

PY="${JPR_AUTO_TRANSCRIBE_PYTHON:-${JARVIS_PYTHON:-${HOME}/selenium_env/venv/bin/python}}"
SCRIPT="${REPO_DIR}/scripts/jarvis_jpr_auto_transcribe.py"
ARGS=()
if [[ -n "${JPR_AUTO_TRANSCRIBE_LIMIT:-}" ]]; then
  [[ "$JPR_AUTO_TRANSCRIBE_LIMIT" == <-> ]] || die "JPR_AUTO_TRANSCRIBE_LIMIT は 0 以上の整数: ${JPR_AUTO_TRANSCRIBE_LIMIT}"
  ARGS+=(--limit "$JPR_AUTO_TRANSCRIBE_LIMIT")
fi
if [[ -n "${JPR_AUTO_TRANSCRIBE_MIN_AGE_MIN:-}" ]]; then
  [[ "$JPR_AUTO_TRANSCRIBE_MIN_AGE_MIN" == <->(|.<->) ]] \
    || die "JPR_AUTO_TRANSCRIBE_MIN_AGE_MIN は 0 以上の数: ${JPR_AUTO_TRANSCRIBE_MIN_AGE_MIN}"
  ARGS+=(--min-age-min "$JPR_AUTO_TRANSCRIBE_MIN_AGE_MIN")
fi
ARGS+=("$@")
CMD=("$PY" "$SCRIPT" "${ARGS[@]}")

if [[ "${JPR_AUTO_TRANSCRIBE_RUNNER_DRY_RUN:-}" == "1" ]]; then
  echo "jpr_auto_transcribe_runner: dry-run（Python は起動しない）"
  echo "  env: ${ENV_FILE}（${ENV_STATE}）"
  echo "  cmd: ${CMD[*]}"
  exit 0
fi

command -v "$PY" >/dev/null 2>&1 || die "Python が見つからない: ${PY}（JPR_AUTO_TRANSCRIBE_PYTHON か JARVIS_PYTHON で指定）"

exec "${CMD[@]}"
