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

# 写す先。試す時だけ SYNC_GIT_REPOS で別の場所へ向ける
GIT_REPOS="${SYNC_GIT_REPOS:-$HOME/git-repos}"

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
)

# 互助会の共有フォルダーは写さない。メンバーの資料が公開リポに入るのを防ぐため（dx_kyouyuu/ は git 側を直接編集する）

# 同期ペア（元 → 先）を配列で定義
SYNC_SRCS=(
  "$HOME/Library/CloudStorage/OneDrive-個人用/215_神・大家さん倶楽部/"
  "$HOME/Library/CloudStorage/OneDrive-個人用/500_Obsidian/"
  "$HOME/Library/CloudStorage/OneDrive-個人用/300_AIリスキリング講座(助成金活用）/"
)
SYNC_DSTS=(
  "$GIT_REPOS/215_kamiooya/"
  "$GIT_REPOS/500_obsidian/"
  "$GIT_REPOS/300_ai/"
)

RSYNC_TIMEOUT="${SYNC_TIMEOUT:-90}"  # 1か所あたりの秒数

# 時間を区切って実行する。時間切れは 124 を返す。
# timeout / gtimeout が無い Mac では、Mac に最初からある perl で区切る。どれも無ければ区切らずに走らせる
run_limited() {
  local t
  for t in timeout gtimeout; do
    if command -v "$t" >/dev/null 2>&1; then
      "$t" "$RSYNC_TIMEOUT" "$@"
      return
    fi
  done
  if command -v perl >/dev/null 2>&1; then
    perl -e 'alarm shift; exec @ARGV or exit 127' "$RSYNC_TIMEOUT" "$@"
    local rc=$?
    [ $rc -eq 142 ] && return 124  # 128 + SIGALRM
    return $rc
  fi
  "$@"
}

sync_one() {
  local src="$1" dst="$2" name="$3" err rc
  if [ ! -d "$src" ]; then
    echo "  ⚠ $name: 同期元が見つかりません（スキップ）"
    return 0
  fi
  echo "  → $name を同期中..."
  # --update: git 側の方が新しいファイルは、クラウドの古い写しで上書きしない
  err=$(run_limited rsync -a --update --ignore-errors \
    "${COMMON_EXCLUDES[@]}" \
    "$src" "$dst" 2>&1 >/dev/null)
  rc=$?
  if [ $rc -eq 0 ]; then
    echo "  ✓ $name: 同期完了"
  elif [ $rc -eq 124 ]; then
    echo "  ⚠ $name: ${RSYNC_TIMEOUT}秒で打ち切り（一部未同期の可能性あり）"
  elif [ $rc -eq 23 ] || [ $rc -eq 24 ]; then
    echo "  ⚠ $name: 一部のファイルを写せませんでした（ほかは完了）: ${err##*$'\n'}"
  else
    echo "  ✗ $name: 同期できませんでした（終了コード $rc）: ${err##*$'\n'}"
  fi
  return $rc
}

sync_all() {
  local failed=0
  echo "$(date '+%Y-%m-%d %H:%M:%S') 同期開始..."
  for i in {1..${#SYNC_SRCS[@]}}; do
    sync_one "${SYNC_SRCS[$i]}" "${SYNC_DSTS[$i]}" "$(basename "${SYNC_DSTS[$i]}")" || failed=1
  done
  echo "$(date '+%Y-%m-%d %H:%M:%S') 同期終わり$( (( failed )) && echo "（写せなかった物あり。上の ⚠ ✗ を見る）")"
  echo ""
  return $failed
}

if [ "${1:-}" = "--check" ]; then
  for src in "${SYNC_SRCS[@]}"; do
    [ -d "$src" ] && echo "✓ $src" || echo "⚠ 見つからない: $src"
  done
elif [ "${1:-}" = "--watch" ]; then
  if ! command -v fswatch >/dev/null 2>&1; then
    echo "✗ fswatch が無いので監視できません。--watch を付けずに実行してください" >&2
    exit 1
  fi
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
  rc=$?
  echo "ヒント: 自動監視するには  ~/git-repos/sync_to_git.sh --watch"
  exit $rc
fi
