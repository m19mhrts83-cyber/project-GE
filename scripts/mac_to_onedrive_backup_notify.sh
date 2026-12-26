#!/bin/zsh
# Mac→OneDrive 写しが失敗した時だけ Slack へ1行知らせる（既存の Webhook 投稿を使う・AI なし）。
# 送れなくても記録（backup.log）は残る。本体 scripts/mac_to_onedrive_backup.sh から呼ばれる。
#
# 使い方:
#   scripts/mac_to_onedrive_backup_notify.sh "<知らせる本文>"            # 投稿する（本体が失敗時に呼ぶ）
#   scripts/mac_to_onedrive_backup_notify.sh --dry-run "<本文>"         # 投稿せず、送り先と本文を表示
#   scripts/mac_to_onedrive_backup_notify.sh --green "<本文>"           # 失敗から戻った時の 🟢（判定: 🟢 を明示）
#
# 設定（すべて省略可。既定は今までの動きと同じ）:
#   MAC_ONEDRIVE_NOTIFY_ENV_FILE  秘密（Webhook URL）を読むファイル。既定 $HOME/git-repos/.env.jarvis_private
#                                 （ここに下の設定を書いてもよい。値はこのスクリプトでは表示しない）
#   JARVIS_PYTHON                 投稿に使う python。既定 $HOME/selenium_env/venv/bin/python、無ければ python3
#   MAC_ONEDRIVE_NOTIFY_CHANNEL   投稿先の論理名（jarvis_slack_webhook_post.py の --channel）。既定 ops
#   MAC_ONEDRIVE_NOTIFY_TAG       本文の頭の札。既定 【ops】
#   MAC_ONEDRIVE_NOTIFY_LOG       本文に添える記録の場所。既定 ~/Library/Logs/mac_onedrive_backup/backup.log
#   MAC_ONEDRIVE_NOTIFY_POSTER    投稿スクリプト。既定 <このリポ>/scripts/jarvis_slack_webhook_post.py
#   MAC_ONEDRIVE_NOTIFY_DRY_RUN=1 --dry-run と同じ（投稿しない）
#
# 画面・ロック解除は不要（launchd から画面なしで動く）。Selenium も使わない
# （既定の python が selenium_env の venv にあるだけ）。
# テスト: python3 -m unittest scripts.tests.test_mac_to_onedrive_backup_notify
set -u
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"

DRY=0; GREEN=0
while [[ "${1:-}" == --* ]]; do
  case "$1" in
    --dry-run) DRY=1;;
    --green) GREEN=1;;   # 本文に「失敗」が入っても 🔴 と推定させない（jarvis_slack_webhook_post.py の --signal green）
    *) break;;
  esac
  shift
done
MSG="${1:-}"
if [[ -z "$MSG" ]]; then
  echo "使い方: $0 [--dry-run] [--green] \"<本文>\"" >&2
  exit 2
fi

ENVF="${MAC_ONEDRIVE_NOTIFY_ENV_FILE:-$HOME/git-repos/.env.jarvis_private}"
[[ -f "$ENVF" ]] && { set -a; . "$ENVF"; set +a; }

[[ "${MAC_ONEDRIVE_NOTIFY_DRY_RUN:-0}" == "1" ]] && DRY=1
CHANNEL="${MAC_ONEDRIVE_NOTIFY_CHANNEL:-ops}"
TAG="${MAC_ONEDRIVE_NOTIFY_TAG:-【ops】}"
LOG_SHOWN="${MAC_ONEDRIVE_NOTIFY_LOG:-~/Library/Logs/mac_onedrive_backup/backup.log}"
POSTER="${MAC_ONEDRIVE_NOTIFY_POSTER:-$REPO_DIR/scripts/jarvis_slack_webhook_post.py}"

PY="${JARVIS_PYTHON:-$HOME/selenium_env/venv/bin/python}"
if [[ ! -x "$PY" ]]; then
  PY="$(command -v python3 || true)"
  if [[ -z "$PY" ]]; then
    echo "python が見つからないため知らせない（記録は backup.log にある）" >&2
    exit 3
  fi
fi

ARGS=(--channel "$CHANNEL" --text "${TAG}${MSG}（記録: ${LOG_SHOWN}）")
(( GREEN )) && ARGS+=(--signal green)
(( DRY )) && ARGS+=(--dry-run)
"$PY" "$POSTER" "${ARGS[@]}"
