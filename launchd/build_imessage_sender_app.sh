#!/bin/zsh
# iMessage 送信係が Messages を操作するための小さなアプリ（JarvisiMessageSender.app）を作る（2026-12-02）。
#   係の Python は識別子のない ad-hoc 署名なので「オートメーション」の許可を付けられない。
#   bundle id 付きのアプレットに包み、許可の一覧に名前付きで出す。
#
# 使い方:
#   launchd/build_imessage_sender_app.sh          # 無い・ソースが変わった時だけ作る（作り直すと許可が外れるため）
#   launchd/build_imessage_sender_app.sh --force  # 作り直す（許可を付け直す必要あり）
# 作った後: ~/selenium_env/venv/bin/python scripts/jarvis_imessage_send_worker.py --ping
#   → 「"JarvisiMessageSender" から "メッセージ" を制御…」のダイアログで［許可］
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SRC="${REPO_DIR}/scripts/imessage_sender_app/JarvisiMessageSender.applescript"
APP="${JARVIS_IMESSAGE_SENDER_APP:-${HOME}/Applications/JarvisiMessageSender.app}"
BUNDLE_ID="com.matsunoma.jarvis.imessage-sender"
PB=/usr/libexec/PlistBuddy
SHA="$(shasum -a 256 "$SRC" | cut -c1-16)"

if [[ "${1:-}" != "--force" && -f "${APP}/Contents/Info.plist" ]]; then
  OLD="$($PB -c 'Print :JarvisSourceSHA' "${APP}/Contents/Info.plist" 2>/dev/null || true)"
  if [[ "$OLD" == "$SHA" ]]; then
    echo "up to date: ${APP} (${SHA})"
    exit 0
  fi
  echo "source changed (${OLD:-none} → ${SHA}); rebuilding. 許可は付け直しになります"
fi

mkdir -p "$(dirname "$APP")"
TMP="$(mktemp -d)/JarvisiMessageSender.app"
osacompile -o "$TMP" "$SRC"

PLIST="${TMP}/Contents/Info.plist"
setkey() { $PB -c "Delete :$1" "$PLIST" 2>/dev/null || true; $PB -c "Add :$1 $2 $3" "$PLIST"; }
setkey CFBundleIdentifier string "$BUNDLE_ID"
setkey CFBundleName string "JarvisiMessageSender"
setkey LSUIElement bool true
setkey NSAppleEventsUsageDescription string "Jarvis の iMessage 送信係が、Slack で了承された1通を メッセージ から送るために使います。"
setkey JarvisSourceSHA string "$SHA"

codesign --force --deep --sign - --identifier "$BUNDLE_ID" "$TMP"
rm -rf "$APP"
mv "$TMP" "$APP"
mkdir -p "${HOME}/Library/Application Support/jarvis-imessage-sender/requests"
chmod 700 "${HOME}/Library/Application Support/jarvis-imessage-sender" "${HOME}/Library/Application Support/jarvis-imessage-sender/requests"
codesign -dv "$APP" 2>&1 | grep -E '^(Identifier|Signature)=' || true
echo "built: ${APP}"
