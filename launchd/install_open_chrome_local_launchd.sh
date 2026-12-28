#!/bin/bash
# Mac: KURASHIFT 掲載ページを Google Chrome で開くローカルヘルパーを launchd 登録
#
# 何をする:
#   scripts/jarvis_open_chrome_local.py（127.0.0.1:18765 で待ち、GET /open-chrome?url=... を受けると
#   `open -a "Google Chrome" <url>` で開く小さな HTTP サーバ）を、ログイン中ずっと動く LaunchAgent として登録する。
#   Selenium は使わない（Python 標準ライブラリだけ。venv の Python は置き場の都合で使っているだけ）。
#
# 前提:
#   - macOS に Google Chrome が入っていること。
#   - ログイン中の画面（GUI セッション）があること。目的が「人の画面に Chrome を開く」ことなので、
#     画面なし（headless）では意味をなさない。登録先も gui/<uid> ドメイン。
#
# 設定の置き場（すべて環境変数。指定しなければ従来と同じ値になる）:
#   OPEN_CHROME_LOCAL_PYTHON   使う Python。旧名 PY も読む。
#                              既定: $HOME/selenium_env/venv/bin/python（従来）→ JARVIS_PYTHON → python3 の順で最初にあるもの
#   OPEN_CHROME_LOCAL_LABEL    launchd のラベル（既定 com.matsunoma.jarvis.open-chrome-local）
#   OPEN_CHROME_LOCAL_AGENTS_DIR  plist の置き場（既定 $HOME/Library/LaunchAgents）
#   OPEN_CHROME_LOCAL_LOG_DIR  ログの置き場（既定 $HOME/Library/Logs/jarvis_open_chrome）
#
# 使い方:
#   入れる:   bash launchd/install_open_chrome_local_launchd.sh
#   確かめる: bash launchd/install_open_chrome_local_launchd.sh --dry-run [--plist-out <path>]
#             （plist を標準出力か <path> に書くだけ。launchctl・pkill・curl は呼ばず、ログの置き場も作らない）
#   外す:     bash launchd/install_open_chrome_local_launchd.sh --uninstall
#             （launchctl bootout して plist を消す）
#   動作確認: curl http://127.0.0.1:18765/health
#
# テスト: scripts/tests/test_install_open_chrome_local_launchd.py（--dry-run だけを使う）
set -euo pipefail

usage() {
  sed -n '2,29p' "$0" | sed 's/^# \{0,1\}//'
}

MODE=install
PLIST_OUT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) MODE=dry-run ;;
    --uninstall) MODE=uninstall ;;
    --plist-out)
      [ $# -ge 2 ] || { echo "--plist-out にはパスが要る" >&2; exit 2; }
      PLIST_OUT="$2"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "不明な引数: $1（--help を見てください）" >&2; exit 2 ;;
  esac
  shift
done

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="${OPEN_CHROME_LOCAL_LABEL:-com.matsunoma.jarvis.open-chrome-local}"
AGENTS_DIR="${OPEN_CHROME_LOCAL_AGENTS_DIR:-$HOME/Library/LaunchAgents}"
PLIST="${AGENTS_DIR}/${LABEL}.plist"
LOG_DIR="${OPEN_CHROME_LOCAL_LOG_DIR:-$HOME/Library/Logs/jarvis_open_chrome}"

resolve_python() {
  local c
  for c in "${OPEN_CHROME_LOCAL_PYTHON:-}" "${PY:-}" "$HOME/selenium_env/venv/bin/python" "${JARVIS_PYTHON:-}"; do
    if [ -n "$c" ] && [ -x "$c" ]; then
      echo "$c"; return 0
    fi
  done
  # 明示した値が実行できないときは黙って差し替えない
  if [ -n "${OPEN_CHROME_LOCAL_PYTHON:-}${PY:-}" ]; then
    echo "指定の Python が実行できない: ${OPEN_CHROME_LOCAL_PYTHON:-${PY:-}}" >&2
    return 1
  fi
  command -v python3 || { echo "Python が見つからない（OPEN_CHROME_LOCAL_PYTHON で指定）" >&2; return 1; }
}

xml_escape() {
  local s="$1"
  s="${s//&/&amp;}"; s="${s//</&lt;}"; s="${s//>/&gt;}"
  printf '%s' "$s"
}

render_plist() {
  local py="$1"
  cat <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$(xml_escape "$LABEL")</string>
  <key>ProgramArguments</key>
  <array>
    <string>$(xml_escape "$py")</string>
    <string>-u</string>
    <string>$(xml_escape "$REPO_DIR")/scripts/jarvis_open_chrome_local.py</string>
  </array>
  <key>WorkingDirectory</key>
  <string>$(xml_escape "$REPO_DIR")</string>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>StandardOutPath</key>
  <string>$(xml_escape "$LOG_DIR")/out.log</string>
  <key>StandardErrorPath</key>
  <string>$(xml_escape "$LOG_DIR")/err.log</string>
</dict>
</plist>
EOF
}

case "$MODE" in
  dry-run)
    PYBIN="$(resolve_python)"
    if [ -n "$PLIST_OUT" ]; then
      render_plist "$PYBIN" >"$PLIST_OUT"
      echo "dry-run: wrote ${PLIST_OUT}（launchctl は呼んでいない）" >&2
    else
      render_plist "$PYBIN"
    fi
    exit 0
    ;;
  uninstall)
    launchctl bootout "gui/$(id -u)/${LABEL}" 2>/dev/null || true
    rm -f "$PLIST"
    echo "uninstalled: ${LABEL}"
    exit 0
    ;;
esac

PYBIN="$(resolve_python)"
mkdir -p "$LOG_DIR" "$AGENTS_DIR"

launchctl bootout "gui/$(id -u)/${LABEL}" 2>/dev/null || true
pkill -f 'jarvis_open_chrome_local.py' 2>/dev/null || true

render_plist "$PYBIN" >"$PLIST"

launchctl bootstrap "gui/$(id -u)" "$PLIST"
sleep 1
curl -fsS "http://127.0.0.1:18765/health" && echo ""
echo "installed: ${LABEL}"
echo "endpoint: http://127.0.0.1:18765/open-chrome?url=..."
bash "$(dirname "${BASH_SOURCE[0]}")/../scripts/launchd_cleanmymac_check.sh" "$LABEL" || true
