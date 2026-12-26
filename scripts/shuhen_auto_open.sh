#!/usr/bin/env bash
# 周辺MAP 単独Web（自分用）— ローカルサーバ（scripts/shuhen_auto_server.py）を起動してブラウザで開く。
#
# 使い方:
#   ./scripts/shuhen_auto_open.sh                       # サーバを起動（済みなら再利用）して画面を開く
#   ./scripts/shuhen_auto_open.sh --preset              # 設定の SHUHEN_PRESET_* を入れた状態で開く
#   ./scripts/shuhen_auto_open.sh --caramel             # --preset の旧名（同じ動き）
#   NAME=… ADDRESS=… [TARGET=…] [COUNT=…] ./scripts/shuhen_auto_open.sh
#   ./scripts/shuhen_auto_open.sh --no-open             # 画面を開かず URL だけ出す（画面なし・SSH 先向け）
#   ./scripts/shuhen_auto_open.sh --dry-run [--preset]  # 何も起動せず、使う設定と開く URL を表示
#   ./scripts/shuhen_auto_open.sh --help
#
# 設定（すべて省略可。既定は今までの動きと同じ）:
#   SHUHEN_ENV_FILE     先に読む設定ファイル。既定 <このリポ>/.env.jarvis_private（無ければ読まない）
#                       下の SHUHEN_* もここに書いてよい（値はこのスクリプトでは表示しない秘密を含みうる）
#   SHUHEN_PYTHON       サーバを動かす python。既定 $HOME/selenium_env/venv/bin/python、無ければ python3
#                       （名前に selenium とあるが、この画面は Selenium もブラウザ自動操作も使わない）
#   SHUHEN_AUTO_PORT    待ち受けポート。既定 8770（127.0.0.1 のみ）
#   SHUHEN_AUTO_LOG     サーバの記録。既定 /tmp/shuhen_auto_server.log
#   SHUHEN_OPEN_CMD     URL を開くコマンド。既定 macOS は open、他は xdg-open
#   SHUHEN_NO_OPEN=1    --no-open と同じ
#   SHUHEN_PRESET_NAME / SHUHEN_PRESET_ADDRESS / SHUHEN_PRESET_TARGET / SHUHEN_PRESET_COUNT
#                       --preset で入れる物件名・住所・対象・件数。物件名・住所は公開リポに書かず
#                       設定ファイル（.env.jarvis_private 等）にだけ置く。NAME/ADDRESS は1回だけの指定。
#
# 相手の環境で変える所: SHUHEN_PYTHON（Pillow 等が入った python）、SHUHEN_PRESET_*、必要なら
# SHUHEN_AUTO_PORT。サーバ側の設定（SHUHEN_AUTO_TOKEN・SHUHEN_OSM_PBF 等）は shuhen_auto_server.py を見る。
#
# 画面・ロック解除: サーバ自体は画面なしで動く。画面が要るのは最後に URL を開く所だけで、
# --no-open（または SHUHEN_NO_OPEN=1）で外せる。
# サーバは start_new_session で起動し、親シェル終了に巻き込まれない。
# テスト: python3 -m unittest scripts.tests.test_shuhen_auto_open
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

usage() { sed -n '2,32p' "$0" | sed 's/^# \{0,1\}//'; }

DRY=0
NO_OPEN=0
PRESET=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --preset|--caramel) PRESET=1 ;;
    --dry-run) DRY=1 ;;
    --no-open) NO_OPEN=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "知らない引数: ${1}（--help で使い方）" >&2; exit 2 ;;
  esac
  shift
done

ENVF="${SHUHEN_ENV_FILE:-$ROOT/.env.jarvis_private}"
if [[ -f "$ENVF" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$ENVF"
  set +a
fi

[[ "${SHUHEN_NO_OPEN:-0}" == "1" ]] && NO_OPEN=1

PY="${SHUHEN_PYTHON:-$HOME/selenium_env/venv/bin/python}"
if [[ ! -x "$PY" ]]; then
  PY="$(command -v python3 || true)"
fi
if [[ -z "$PY" ]]; then
  echo "ERROR: python が見つからない（SHUHEN_PYTHON を設定）" >&2
  exit 3
fi
PORT="${SHUHEN_AUTO_PORT:-8770}"
URL="http://127.0.0.1:${PORT}/shuhen-auto.html"
LOG="${SHUHEN_AUTO_LOG:-/tmp/shuhen_auto_server.log}"
if [[ -n "${SHUHEN_OPEN_CMD:-}" ]]; then
  OPEN_CMD="$SHUHEN_OPEN_CMD"
elif [[ "$(uname -s)" == "Darwin" ]]; then
  OPEN_CMD="open"
else
  OPEN_CMD="xdg-open"
fi

# URL の値を %エンコード（値は環境変数で渡し、シェルの引用に混ぜない）
urlq() { V="$1" "$PY" -c 'import os, urllib.parse; print(urllib.parse.quote(os.environ["V"]))'; }

build_qs() {
  local name="$1" address="$2" target="${3:-}" count="${4:-}" qs
  qs="?name=$(urlq "$name")&address=$(urlq "$address")"
  [[ -n "$target" ]] && qs+="&target=$(urlq "$target")"
  if [[ -n "$count" ]]; then
    if [[ ! "$count" =~ ^[0-9]+$ ]]; then
      echo "ERROR: 件数は数字で（受け取った値: ${count}）" >&2
      return 2
    fi
    qs+="&count=${count}"
  fi
  printf '%s' "$qs"
}

QS=""
if (( PRESET )); then
  if [[ -z "${SHUHEN_PRESET_NAME:-}" || -z "${SHUHEN_PRESET_ADDRESS:-}" ]]; then
    echo "ERROR: --preset には SHUHEN_PRESET_NAME と SHUHEN_PRESET_ADDRESS が要る（${ENVF##*/} などに書く）" >&2
    exit 2
  fi
  QS="$(build_qs "$SHUHEN_PRESET_NAME" "$SHUHEN_PRESET_ADDRESS" \
    "${SHUHEN_PRESET_TARGET:-ファミリー}" "${SHUHEN_PRESET_COUNT:-15}")"
elif [[ -n "${NAME:-}" && -n "${ADDRESS:-}" ]]; then
  QS="$(build_qs "$NAME" "$ADDRESS" "${TARGET:-}" "${COUNT:-}")"
fi

if (( DRY )); then
  if [[ -f "$ENVF" ]]; then echo "設定ファイル: ${ENVF}（読んだ）"; else echo "設定ファイル: ${ENVF}（無し）"; fi
  echo "python: ${PY}"
  echo "ポート: ${PORT}"
  echo "記録: ${LOG}"
  if (( NO_OPEN )); then echo "開く: しない（--no-open）"; else echo "開く: ${OPEN_CMD}"; fi
  echo "URL: ${URL}${QS}"
  echo "（--dry-run: サーバ起動・画面表示はしていない）"
  exit 0
fi

health_ok() {
  curl -sf --max-time 2 "http://127.0.0.1:${PORT}/api/health" >/dev/null 2>&1
}

start_server() {
  echo "Starting shuhen_auto_server on :${PORT} …"
  export SHUHEN_AUTO_PORT="$PORT"
  # 新しいセッションで起動（Cursor/シェル終了で SIGTERM されない）
  "$PY" - <<'PY'
import os, subprocess, sys
from pathlib import Path
root = Path(os.environ["ROOT"])
py = os.environ["PY"]
log = os.environ["LOG"]
env = os.environ.copy()
env["SHUHEN_AUTO_PORT"] = os.environ["PORT"]
logf = open(log, "a", buffering=1)
subprocess.Popen(
    [py, str(root / "scripts" / "shuhen_auto_server.py")],
    cwd=str(root),
    env=env,
    stdout=logf,
    stderr=subprocess.STDOUT,
    start_new_session=True,
    close_fds=True,
)
print("spawned", flush=True)
PY
  for _ in $(seq 1 40); do
    health_ok && return 0
    sleep 0.25
  done
  echo "ERROR: server did not become healthy. See ${LOG}" >&2
  tail -30 "$LOG" >&2 || true
  return 1
}

export ROOT PY PORT LOG
if ! health_ok; then
  start_server
fi

echo "API: $(curl -sf --max-time 2 "http://127.0.0.1:${PORT}/api/health")"
if (( NO_OPEN )); then
  echo "URL: ${URL}${QS}"
else
  $OPEN_CMD "${URL}${QS}"
  echo "Opened ${URL}${QS}"
fi
