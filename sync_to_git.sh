#!/bin/zsh
# =============================================
# sync_to_git.sh
# クラウドフォルダの変更を git-repos に自動同期する
#
# 使い方:
#   手動実行:  ~/git-repos/sync_to_git.sh
#   自動監視:  ~/git-repos/sync_to_git.sh --watch
#   場所の確認: ~/git-repos/sync_to_git.sh --check（同期元が見つかるかを出すだけ。写さない）
# =============================================

GIT_REPOS="$HOME/git-repos"

COMMON_EXCLUDES=(
  --exclude='.git'
  --exclude='.gitignore'
  --exclude='.venv'
  --exclude='**/.venv'
  --exclude='.cursor/projects'
  --exclude='.cursor/rules'
  --exclude='.obsidian'
  --exclude='.vscode'
  --exclude='.DS_Store'
  # プログラムの正本は git 側。Drive に残る古い写しで上書きしない
  --exclude='/03_outputs/ai_news_save/'
)

# 互助会の共有フォルダー（法人 Drive の共有ドライブ。個人のマイドライブにある同名の古いフォルダは使わない）。
# 名前は config/dx_shared_folder_names.txt を上から順に探す。見つからない時は存在しないパスになり、同期を飛ばす
DX_SRC=()
while IFS= read -r name || [ -n "$name" ]; do
  [[ -z "$name" || "$name" == \#* ]] && continue
  DX_SRC=("$HOME"/Library/CloudStorage/GoogleDrive-*/"共有ドライブ/東海DX互助会 メンバー共有/$name"(N/[1]))
  (( ${#DX_SRC} )) && break
done < "${0:A:h}/config/dx_shared_folder_names.txt"

# 同期ペア（元 → 先）を配列で定義
SYNC_SRCS=(
  "$HOME/Library/CloudStorage/OneDrive-個人用/215_神・大家さん倶楽部/"
  "$HOME/Library/CloudStorage/OneDrive-個人用/500_Obsidian/"
  "$HOME/Library/CloudStorage/OneDrive-個人用/300_AIリスキリング講座(助成金活用）/"
  "${DX_SRC[1]:-$HOME/Library/CloudStorage/DX互助会_未接続}/"
)
SYNC_DSTS=(
  "$GIT_REPOS/215_kamiooya/"
  "$GIT_REPOS/500_obsidian/"
  "$GIT_REPOS/300_ai/"
  "$GIT_REPOS/dx_kyouyuu/"
)

RSYNC_TIMEOUT=90

sync_one() {
  local src="$1" dst="$2" name="$3"
  if [ ! -d "$src" ]; then
    echo "  ⚠ $name: 同期元が見つかりません（スキップ）"
    return
  fi
  echo "  → $name を同期中..."
  gtimeout ${RSYNC_TIMEOUT} rsync -a --ignore-errors \
    "${COMMON_EXCLUDES[@]}" \
    "$src" "$dst" 2>/dev/null
  local rc=$?
  if [ $rc -eq 124 ]; then
    echo "  ⚠ $name: ${RSYNC_TIMEOUT}秒で打ち切り（一部未同期の可能性あり）"
  elif [ $rc -ne 0 ]; then
    echo "  ⚠ $name: 一部エラーあり（同期可能な分は完了）"
  else
    echo "  ✓ $name: 同期完了"
  fi
}

sync_all() {
  echo "$(date '+%Y-%m-%d %H:%M:%S') 同期開始..."
  for i in {1..${#SYNC_SRCS[@]}}; do
    sync_one "${SYNC_SRCS[$i]}" "${SYNC_DSTS[$i]}" "$(basename "${SYNC_DSTS[$i]}")"
  done
  echo "$(date '+%Y-%m-%d %H:%M:%S') 同期完了"
  echo ""
}

if [ "${1:-}" = "--check" ]; then
  for src in "${SYNC_SRCS[@]}"; do
    [ -d "$src" ] && echo "✓ $src" || echo "⚠ 見つからない: $src"
  done
elif [ "${1:-}" = "--watch" ]; then
  echo "=== 自動同期モード（ファイル変更を監視中）==="
  echo "終了するには Ctrl+C を押してください"
  echo ""

  sync_all

  WATCH_DIRS=()
  for src in "${SYNC_SRCS[@]}"; do
    [ -d "$src" ] && WATCH_DIRS+=("$src")
  done

  fswatch -o --latency=10 \
    --exclude='\.git' --exclude='\.DS_Store' --exclude='\.venv' \
    --exclude='\.cursor/projects' --exclude='\.cursor/rules' \
    --exclude='\.obsidian' --exclude='\.vscode' \
    "${WATCH_DIRS[@]}" | while read -r _count; do
    sync_all
  done
else
  sync_all
  echo "ヒント: 自動監視するには  ~/git-repos/sync_to_git.sh --watch"
fi
