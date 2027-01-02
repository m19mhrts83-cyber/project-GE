#!/bin/bash
# Cursor／Codex／Grok 用 Notion MCP。トークンは mcp.json に書かず .env.jarvis_private から読む。
#
# 2027-01-03（アイテム622）: 以前は .env を `set -a; source` で丸ごと export してから npx を起動していたので、
# Notion と関係ない秘密（Slack の通知先など）まで MCP の子プロセスの環境に入り、12/25 には ps の表示に
# 「npm exec @notionhq/notion-mcp-server SLACK_WEBHOOK_…=…」の形で出た（npm が自分のプロセス名を
# 短く書き換えた後、macOS の ps が引数の後ろにある環境の文字列まで引数として読んだため）。
# 今は NOTION_API_TOKEN の1行だけを読み、最小の環境（env -i）で起動する。他の鍵は渡さない。
#
# 差し替え（相手の環境で変える所）: JARVIS_PRIVATE_ENV（.env の場所）、JARVIS_NPX（npx の場所）
set -euo pipefail
ENV_FILE="${JARVIS_PRIVATE_ENV:-$HOME/git-repos/.env.jarvis_private}"
if [[ ! -f "$ENV_FILE" ]]; then
  echo "jarvis_notion_mcp: $ENV_FILE がありません" >&2
  exit 1
fi
# NOTION_API_TOKEN の行だけを読む（source しない＝他の行は評価も export もしない）
line="$(grep -E '^[[:space:]]*(export[[:space:]]+)?NOTION_API_TOKEN=' "$ENV_FILE" | tail -n 1 || true)"
token="${line#*=}"
token="${token%$'\r'}"
# 前後の引用符を外す
if [[ "$token" == \"*\" || "$token" == \'*\' ]]; then
  token="${token:1:${#token}-2}"
fi
unset line
if [[ -z "$token" ]]; then
  echo "jarvis_notion_mcp: NOTION_API_TOKEN 未設定" >&2
  exit 1
fi
NPX="${JARVIS_NPX:-/usr/local/bin/npx}"
if [[ ! -x "$NPX" ]]; then
  NPX="$(command -v npx)"
fi
# 起動引数には秘密を載せない（"$@" は呼び出し側の MCP 設定の args だけ）。環境は最小に絞る。
exec /usr/bin/env -i \
  HOME="$HOME" USER="${USER:-}" LOGNAME="${LOGNAME:-${USER:-}}" \
  PATH="$(dirname "$NPX"):/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin" \
  TMPDIR="${TMPDIR:-/tmp}" LANG="${LANG:-en_US.UTF-8}" \
  NOTION_TOKEN="$token" \
  "$NPX" -y @notionhq/notion-mcp-server "$@"
