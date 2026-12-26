#!/bin/zsh
# =============================================================
# jarvis_repo_onedrive_mirror.sh
# ~/git-repos → OneDrive 疎ミラー（.git なし・秘密除外）
#
# 方針（2026-09-19 Jarvis 合意）:
#   - コードの本線は GitHub（m19mhrts83-cyber/project-GE）。
#     本ミラーは OneDrive 上の「疎コピー」であり正ではない。
#   - 秘密は age（scripts/jarvis_private_backup.py）。
#     平文 .env は OneDrive に置かない。
#   - 既定は dry-run。--apply で本番。
#
# 対象の決め方:
#   git ls-files --cached --others --exclude-standard
#   → .gitignore を単一の正とする（node_modules / .next / .venv /
#     __pycache__ / .git / .DS_Store 等は自動で外れる）
#   さらに .gitignore をすり抜ける秘密の実体を明示除外する。
#
# rsync を使わない理由:
#   macOS 標準は openrsync で --from0 非対応、
#   --files-from と --delete の併用も効かない（実測）。
#   正確な dry-run 報告のため自前で比較・転送する。
#
# 使い方:
#   scripts/jarvis_repo_onedrive_mirror.sh                 # dry-run（報告のみ）
#   scripts/jarvis_repo_onedrive_mirror.sh --apply         # 本番
#   scripts/jarvis_repo_onedrive_mirror.sh --init --apply  # 初回（既存宛先を明示承認）
# =============================================================
set -euo pipefail

# 実体化: launchd 配下はオンラインのみのファイルの実体化が既定で無効で、写し先の上書きが
#   "Resource deadlock avoided" になる（12/6〜12/20 に毎回 700 件近く飛ばした原因）。
#   mac_to_onedrive_backup.sh と同じく、有効にしてから自分を起動し直す（子の cp にも引き継がれる）。
MATERIALIZE="${0:A:h}/macos_materialize_dataless.py"
if [[ -n "${JARVIS_MIRROR_REEXEC:-}" ]]; then
  unset JARVIS_MIRROR_REEXEC
elif [[ "$OSTYPE" == darwin* && -f "$MATERIALIZE" ]]; then
  export JARVIS_MIRROR_REEXEC=1
  exec /usr/bin/python3 "$MATERIALIZE" /bin/zsh "${0:A}" "$@"
fi

# 試験用の上書き: JARVIS_MIRROR_CP（cp の場所）・JARVIS_MIRROR_TRIES・_RETRY_WAIT・_LOCK_MAX・_GIVEUP_RUN
CP="${JARVIS_MIRROR_CP:-/bin/cp}"
TRIES="${JARVIS_MIRROR_TRIES:-3}"            # ロックの失敗だけを、全部で何回試すか
RETRY_WAIT="${JARVIS_MIRROR_RETRY_WAIT:-60}" # やり直すまでの秒
LOCK_MAX="${JARVIS_MIRROR_LOCK_MAX:-10}"     # 最後まで飛ばした数がこれを越えたら失敗（終了コード1）
GIVEUP_RUN="${JARVIS_MIRROR_GIVEUP_RUN:-20}" # この数だけ続けて失敗したら、その回は残りを試さない

REPO_DIR="${HOME}/git-repos"
ONEDRIVE_ROOT="${HOME}/Library/CloudStorage/OneDrive-個人用"
DEST="${ONEDRIVE_ROOT}/999_ドキュメント/git-repos_code_mirror"
MARKER=".jarvis_repo_mirror"
# OneDrive 自身の隠し印（.849C...）は消えることがあるため頼らない。
# 自前の印を 999_ドキュメント 内に置き、実在と CloudStorage 配下かで未マウントを判定する。
CLOUD_BASE="${HOME}/Library/CloudStorage"
SENTINEL="${ONEDRIVE_ROOT}/999_ドキュメント/.jarvis_mount_sentinel"

APPLY=0
INIT=0

usage() {
  cat <<'EOF'
usage: jarvis_repo_onedrive_mirror.sh [--apply] [--init]

  (no option)  dry-run。転送予定・削除予定・除外ヒットを報告するだけ
  --apply      実際にミラーを更新する
  --init       既存の宛先にマーカーが無くても --apply を許可（初回のみ）
  -h, --help   このヘルプ
EOF
}

for arg in "$@"; do
  case "$arg" in
    --apply) APPLY=1 ;;
    --init)  INIT=1 ;;
    -h|--help) usage; exit 0 ;;
    *) print -u2 "[mirror][ERROR] unknown option: $arg"; usage; exit 2 ;;
  esac
done

die() { print -u2 "[mirror][ERROR] $*"; exit 1 }

# ---- 前提チェック（未マウント時に転送・削除しない）------------
[[ -d "${REPO_DIR}/.git" ]] || die "リポジトリが見つかりません: ${REPO_DIR}"
[[ -d "${ONEDRIVE_ROOT}" ]] || die "OneDrive が未マウントです: ${ONEDRIVE_ROOT}"
[[ -d "${ONEDRIVE_ROOT}/999_ドキュメント" ]] || die "退避先の親がありません（未マウントの疑い）: 999_ドキュメント"
# 実体がクラウドストレージ配下か（ローカルの空フォルダ・別ボリュームへの誤書き込み防止）
_real_root="${ONEDRIVE_ROOT:A}"
_real_base="${CLOUD_BASE:A}"
[[ "${_real_root}" == "${_real_base}"/* ]] || die "写し先が CloudStorage 配下ではありません: ${_real_root}"
# 自前の印: 無ければ初回に1回だけ作る（親が実在・クラウド配下と確認済みの時のみ）
if [[ ! -e "${SENTINEL}" ]]; then
  if [[ "$APPLY" -eq 1 ]]; then
    print -r -- "jarvis repo mirror mount sentinel (do not delete)" > "${SENTINEL}" \
      || die "自前の印を作れません: ${SENTINEL}"
    print -- "[mirror] 自前の印を作成: ${SENTINEL}"
  else
    print -- "[mirror] 自前の印が未作成（--apply の初回に作成）: ${SENTINEL}"
  fi
fi

cd "$REPO_DIR"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

# ---- 1. 対象リスト（.gitignore を正とする）--------------------
git ls-files -z --cached --others --exclude-standard > "$tmp/all.nul"
n_entries=$(tr -cd '\0' < "$tmp/all.nul" | wc -c | tr -d ' ')
tr '\0' '\n' < "$tmp/all.nul" > "$tmp/all.txt"
n_lines=$(wc -l < "$tmp/all.txt" | tr -d ' ')

[[ "$n_entries" == "$n_lines" ]] || die "ファイル名に改行を含むものがあります（安全のため中止）"
[[ "$n_entries" -gt 0 ]] || die "対象ファイルが 0 件です（削除事故防止のため中止）"

# ---- 2. 秘密の明示除外（.gitignore をすり抜ける実体がある）----
: > "$tmp/keep.txt"
: > "$tmp/excl.txt"
: > "$tmp/gone.txt"
typeset -A keep_set

while IFS= read -r f; do
  [[ -z "$f" ]] && continue
  b="${f:t}"
  lb="${b:l}"
  lf="${f:l}"
  cat=""

  if [[ "$lb" == ".env" || ( "$lb" == .env.* && "$lb" != *.example ) ]]; then
    cat="env"                       # 平文 .env（*.example は残す）
  elif [[ "$lf" == *token*.json* ]]; then
    cat="token"                     # token*.json / *.json.bak_* / *.polluted_* 込み
  elif [[ "$lf" == *credentials*.json* ]]; then
    cat="credentials"
  elif [[ "$lf" == *.pem || "$lf" == *.key ]]; then
    cat="key"
  elif [[ "$lf" == *.polluted_* || "$lf" == *.bak_* || "$lf" == *.expired ]]; then
    cat="junk"                      # 退避・汚染の残骸
  fi

  if [[ -n "$cat" ]]; then
    print -r -- "${cat}	${f}" >> "$tmp/excl.txt"
  elif [[ ! -e "${REPO_DIR}/${f}" && ! -L "${REPO_DIR}/${f}" ]]; then
    # index にはあるが作業ツリーに実体が無い（削除済み・壊れたリンク）
    print -r -- "$f" >> "$tmp/gone.txt"
  else
    print -r -- "$f" >> "$tmp/keep.txt"
    keep_set["$f"]=1
  fi
done < "$tmp/all.txt"

n_keep=$(wc -l < "$tmp/keep.txt" | tr -d ' ')
[[ "$n_keep" -gt 0 ]] || die "除外後にファイルが 0 件です（削除事故防止のため中止）"

# ---- 3. 差分判定（size + mtime）-------------------------------
typeset -i n_new=0 n_upd=0 n_same=0 bytes_copy=0 bytes_total=0
: > "$tmp/new.txt"
: > "$tmp/upd.txt"

while IFS= read -r f; do
  src="${REPO_DIR}/${f}"
  dst="${DEST}/${f}"
  sstat="$(stat -f '%z %m' "$src" 2>/dev/null || print '0 0')"
  sz="${sstat%% *}"
  bytes_total=$((bytes_total + sz))

  if [[ ! -e "$dst" && ! -L "$dst" ]]; then
    n_new+=1
    bytes_copy=$((bytes_copy + sz))
    print -r -- "$f" >> "$tmp/new.txt"
  elif [[ "$sstat" != "$(stat -f '%z %m' "$dst" 2>/dev/null || print '')" ]]; then
    n_upd+=1
    bytes_copy=$((bytes_copy + sz))
    print -r -- "$f" >> "$tmp/upd.txt"
  else
    n_same+=1
  fi
done < "$tmp/keep.txt"

# ---- 4. 削除予定（ミラーなので宛先の余剰は消す）---------------
: > "$tmp/del.txt"
if [[ -d "$DEST" ]]; then
  while IFS= read -r p; do
    [[ -z "$p" ]] && continue
    rel="${p#${DEST}/}"
    [[ "$rel" == "$MARKER" ]] && continue
    # 添字は必ずクォート（zsh は非クォート添字をグロブ展開してしまう）
    if [[ -z "${keep_set["$rel"]:-}" ]]; then
      print -r -- "$rel" >> "$tmp/del.txt"
    fi
  done < <(find "$DEST" -type f 2>/dev/null)
fi
n_del=$(wc -l < "$tmp/del.txt" | tr -d ' ')

# ---- 5. 宛先ガード（他人のフォルダを消さない）-----------------
if [[ "$APPLY" -eq 1 && "$INIT" -eq 0 && -d "$DEST" && -n "$(ls -A "$DEST" 2>/dev/null)" && ! -e "${DEST}/${MARKER}" ]]; then
  die "宛先が既存かつマーカー ${MARKER} がありません。初回は --init を明示してください"
fi

# ---- 6. 報告 --------------------------------------------------
hr() { awk -v b="$1" 'BEGIN{ if (b>=1073741824) printf "%.1f GB", b/1073741824; else if (b>=1048576) printf "%.1f MB", b/1048576; else printf "%.1f KB", b/1024 }'; }
n_excl=$(wc -l < "$tmp/excl.txt" | tr -d ' ')
n_gone=$(wc -l < "$tmp/gone.txt" | tr -d ' ')

print -- "[mirror] source   : ${REPO_DIR}"
print -- "[mirror] dest     : ${DEST}"
if [[ "$APPLY" -eq 1 ]]; then print -- "[mirror] mode     : APPLY"; else print -- "[mirror] mode     : DRY-RUN（--apply で本番）"; fi
print -- "[mirror] 対象      : ${n_keep} ファイル / $(hr "$bytes_total")"
print -- "[mirror] 除外      : ${n_excl} 件"
if [[ "$n_excl" -gt 0 ]]; then
  awk -F'\t' '{c[$1]++} END{for (k in c) printf "           %-12s %d\n", k, c[k]}' "$tmp/excl.txt" | sort
  print -- "[mirror] 除外例    :"
  awk -F'\t' '{printf "           [%s] %s\n", $1, $2}' "$tmp/excl.txt" | head -8
fi
if [[ "$n_gone" -gt 0 ]]; then
  print -- "[mirror] 実体なし  : ${n_gone} 件（index にあるが作業ツリーに無い）"
  sed 's/^/           ? /' "$tmp/gone.txt" | head -5
fi
print -- "[mirror] 差分      : 新規 ${n_new} / 更新 ${n_upd} / 同一 ${n_same}"
print -- "[mirror] 転送予定  : $((n_new + n_upd)) ファイル / $(hr "$bytes_copy")"
print -- "[mirror] 削除予定  : ${n_del}"
if [[ "$n_del" -gt 0 ]]; then
  sed 's/^/           - /' "$tmp/del.txt" | head -10
fi

if [[ "$APPLY" -eq 0 ]]; then
  print -- "[mirror] 結果      : dry-run のため未変更"
  exit 0
fi

# ---- 7. 適用 --------------------------------------------------
# 写し先が「オンラインのみ」(dataless) だと、launchd の回は cp が "Resource deadlock avoided" で必ず失敗する
# （実体化が既定で無効なため。上の「実体化」で直した・2026-12-26 に実物で再現）。
# 同期中・OneDrive アプリ停止時の "Operation timed out" も含め、OneDrive 側の都合は間をあけて数回やり直す。
# 続けて失敗した時は OneDrive 自体が応えていないとみて、その回は残りを試さず次の回へ送る（1件ごとの待ちで何時間もかけない）。
mkdir -p "$DEST"
typeset -i n_copied=0 n_locked=0 n_other=0 n_try=1 n_run=0
cp_one() {  # $1=相対パス。stderr を $tmp/cp.err に残す
  mkdir -p "${DEST}/${1:h}" 2>"$tmp/cp.err" && \
    "$CP" -pP "${REPO_DIR}/${1}" "${DEST}/${1}" 2>>"$tmp/cp.err"
}
cat "$tmp/new.txt" "$tmp/upd.txt" > "$tmp/todo.txt"
while true; do
  : > "$tmp/locked.txt"
  n_run=0
  while IFS= read -r f; do
    if [[ "$n_run" -ge "$GIVEUP_RUN" ]]; then
      print -r -- "$f" >> "$tmp/locked.txt"
    elif cp_one "$f"; then
      n_copied+=1
      n_run=0
    elif grep -qE 'Resource deadlock avoided|Operation timed out' "$tmp/cp.err"; then
      print -r -- "$f" >> "$tmp/locked.txt"
      n_run+=1
    else
      n_other+=1
      n_run=0
      [[ "$n_other" -le 5 ]] && print -u2 "[mirror][ERROR] cp 失敗（ロック以外）: ${f}: $(head -c 200 "$tmp/cp.err")"
    fi
  done < "$tmp/todo.txt"
  n_locked=$(wc -l < "$tmp/locked.txt" | tr -d ' ')
  [[ "$n_locked" -eq 0 || "$n_try" -ge "$TRIES" ]] && break
  print -- "[mirror] ${n_try}回目: ロックで ${n_locked} 件残った。${RETRY_WAIT}秒待ってやり直す"
  sleep "$RETRY_WAIT"
  mv "$tmp/locked.txt" "$tmp/todo.txt"
  n_try+=1
done
if [[ "$n_locked" -gt 0 ]]; then
  print -- "[mirror] ロックで飛ばした: ${n_locked} 件（${n_try}回試した。次回に回す）"
  sed 's/^/           ~ /' "$tmp/locked.txt" | head -5
fi
if [[ "$n_other" -gt 0 ]]; then
  die "ロック以外の cp エラーが ${n_other} 件ありました"
fi
if [[ "$n_locked" -gt 0 && "$n_copied" -eq 0 ]]; then
  die "転送対象 ${n_locked} 件がすべてロックで飛ばされました"
fi

while IFS= read -r rel; do
  [[ -z "$rel" ]] && continue
  rm -f "${DEST}/${rel}"
done < "$tmp/del.txt"

find "$DEST" -type d -empty -delete 2>/dev/null || true

# 大量に飛ばした回は成功にしない。印（updated）も書き換えず、最後に写し切れた日が残るようにする
if [[ "$n_locked" -gt "$LOCK_MAX" ]]; then
  die "ロックで飛ばした数が多すぎます: ${n_locked} 件（許容 ${LOCK_MAX} 件）。写し切れていません"
fi

cat > "${DEST}/${MARKER}" <<EOF
Jarvis repo mirror (sparse, no .git)
source : ${REPO_DIR}
updated: $(date '+%Y-%m-%d %H:%M:%S %z')
files  : ${n_keep}
note   : コードの正は GitHub。秘密は age。ここは疎コピー。
EOF

print -- "[mirror] 結果      : 適用完了（写した ${n_copied} / 新規 ${n_new} / 更新 ${n_upd} / 削除 ${n_del} / ロックで飛ばした ${n_locked}）"
