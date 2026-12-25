#!/bin/zsh
# アイテム454: Mac だけにある物（GitHub・Supabase に予備が無い物）を OneDrive へ写す。AI は呼ばない。
# 写す＝コピー（rsync -a・--delete なし）。元は動かさない・消さない。写し先から消えた物も消さない。
# 秘密（.env・token・鍵・認証・ブラウザのログイン情報）は写さない。除外の一覧は docs/Mac_OneDrive写し_20261213.md。
# 使い方: scripts/mac_to_onedrive_backup.sh [--dry-run]   記録: ~/Library/Logs/mac_onedrive_backup/backup.log（1行ずつ）
# -W（丸ごと写し）: 写し先が OneDrive の「オンラインのみ」(dataless) だと、差分を作るために写し先を読む所で
#   macOS 標準の rsync(openrsync) が「mmap: Resource deadlock avoided」で止まり、その元全体が rc1 になる（アイテム585・12/21〜）。
#   変わっていない物は大きさ・時刻で飛ばすので、読みもダウンロードもしない。
#   ただし変わった物は -W でも写し先を mmap する（12/25 に実物で再現）。止まらないために要るのは下の「実体化」のほう。
# 失敗した元は、エラーのファイル名を1つだけ記録の行に出す（例: orca-bots=失敗(rc1:001/MEMORY.md mmap)）。
# 試験用の上書き: MAC_ONEDRIVE_RSYNC（rsync の場所）・MAC_ONEDRIVE_NOTIFY（失敗の知らせ）
# 実体化: -W にしても launchd の回だけ「mmap: Resource deadlock avoided」が残った（12/23 03:30 は2つの元が rc1。
#   前日 12/22 08:25 に手で回した時は全部 ok）。launchd 配下はオンラインのみのファイルの実体化が既定で無効なので、
#   WeStudy の runner と同じく有効にしてから自分を起動し直す（子の rsync にも引き継がれる・アイテム589）。
# 再試行: rsync は1ファイルの失敗でその元全体を止めることがある（rc1）。書き換え中の元は rc23（truncated）になる。
#   どちらも少し待てば通りうるので、0 以外で終わった元だけ待ってからもう一度流す（最大 MAC_ONEDRIVE_TRIES 回・既定3、
#   間は MAC_ONEDRIVE_RETRY_WAIT 秒・既定30）。やり直して通った元は記録に「再試行n」と付く。最後まで駄目なら今まで通り失敗・部分。
#   各回のエラーは last_<名前>.err に残す（アイテム585）。
# 戻った知らせ: 失敗（🔴）を知らせたあと、初めて全部 ok になった回だけ 🟢 を1回出す（毎晩の 🟢 は出さない）。
#   KPI の「続いている赤」（jarvis_red_streaks.py）は 🟢 が来るか 8日赤が来ないまで閉じないので、
#   直ったあとも赤が残っていた（12/23 夜から ok なのに 12/24 も赤・アイテム589）。
#   状態は $LOG_DIR/notified_state（fail / ok）。無い時は記録に直近8日の FAIL があれば fail とみなす。
set -uo pipefail
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
MATERIALIZE="${MAC_ONEDRIVE_MATERIALIZE:-$REPO_DIR/scripts/macos_materialize_dataless.py}"
if [[ -n "${MAC_ONEDRIVE_MATERIALIZE_REEXEC:-}" ]]; then
  unset MAC_ONEDRIVE_MATERIALIZE_REEXEC
elif [[ "$OSTYPE" == darwin* && -f "$MATERIALIZE" ]]; then
  export MAC_ONEDRIVE_MATERIALIZE_REEXEC=1
  exec /usr/bin/python3 "$MATERIALIZE" /bin/zsh "${0:A}" "$@"
fi
MAIN="$HOME/git-repos"   # Mac だけの状態（.jarvis_state 等）は main checkout にある。worktree からでもここを見る
DRY=""; [[ "${1:-}" == "--dry-run" ]] && DRY="-n"
DEST_ROOT="${MAC_ONEDRIVE_DEST:-$HOME/Library/CloudStorage/OneDrive-個人用/90_Macの写し}"
LOG_DIR="$HOME/Library/Logs/mac_onedrive_backup"; LOG="$LOG_DIR/backup.log"
mkdir -p "$LOG_DIR"
RSYNC="${MAC_ONEDRIVE_RSYNC:-rsync}"
NOTIFY="${MAC_ONEDRIVE_NOTIFY:-$REPO_DIR/scripts/mac_to_onedrive_backup_notify.sh}"
TRIES="${MAC_ONEDRIVE_TRIES:-3}"; RETRY_WAIT="${MAC_ONEDRIVE_RETRY_WAIT:-30}"
[[ "$TRIES" == <1-> ]] || TRIES=3
[[ "$RETRY_WAIT" == <0-> ]] || RETRY_WAIT=30
[[ -n "$DRY" ]] && TRIES=1
STAMP="$(date '+%Y-%m-%d %H:%M:%S')"; T0=$SECONDS

# 共通の除外: 秘密・作り直せる物・キャッシュ
COMMON_EXCLUDES=(
  --exclude='.env' --exclude='.env.*' --exclude='*.env'
  --exclude='token*.json' --exclude='*token*.json' --exclude='*.pem' --exclude='*.key' --exclude='*.p12' --exclude='*.pfx'
  --exclude='*credentials*' --exclude='*creds*' --exclude='*.bak' --exclude='*.bak.*' --exclude='*jarvis_private*' --exclude='*private*.json' --exclude='night_triage/queue.json' --exclude='*passw*' --exclude='*apikey*' --exclude='*api_key*' --exclude='*secret*' --exclude='id_rsa*' --exclude='id_ed25519*' --exclude='*.keychain*'
  --exclude='*cookie*' --exclude='*Cookies*' --exclude='*storage_state*' --exclude='*.1pux' --exclude='*.kdbx'
  --exclude='.credentials' --exclude='1password*' --exclude='1Password*'
  --exclude='node_modules' --exclude='.venv' --exclude='.venv*' --exclude='venv' --exclude='__pycache__' --exclude='*.pyc'
  --exclude='.cache' --exclude='Cache' --exclude='Caches' --exclude='.next' --exclude='.DS_Store' --exclude='*.log'
  --exclude='.git' --exclude='*.sock' --exclude='*.lock' --exclude='*.sqlite-shm' --exclude='*.sqlite-wal'
)

# 名前|元|追加の除外（スペース区切りのパターン）。作業中のフォルダは Mac に置いたまま・コピーだけ
SOURCES=(
  "orca-bots|$HOME/.orca/bots/|"
  "jarvis-local-share|$HOME/.local/share/jarvis/|"
  "jarvis-reports|$HOME/.jarvis_reports/|"
  "jarvis-state|$MAIN/.jarvis_state/|mf_me_browser_profile* cursor_usage_chrome cursor_usage_profile account-security 1password_migration transfer_session uiux_shots backups"
  "agent-handoff|$MAIN/agent-handoff/|private-backups"
)

if [[ ! -d "$(dirname "$DEST_ROOT")" ]]; then
  echo "$STAMP | FAIL | OneDrive フォルダが見つからない: $(dirname "$DEST_ROOT")" >>"$LOG"; 
  "$NOTIFY" "OneDrive フォルダが見つからず写せなかった" 2>/dev/null || true
  exit 1
fi
mkdir -p "$DEST_ROOT"

TOTAL_FILES=0; TOTAL_BYTES=0; NOK=0; NPART=0; NFAIL=0; DETAIL=""
for ent in "${SOURCES[@]}"; do
  name="${ent%%|*}"; rest="${ent#*|}"; src="${rest%%|*}"; extra="${rest#*|}"
  if [[ ! -d "$src" ]]; then DETAIL+=" ${name}=元なし"; NFAIL=$((NFAIL+1)); continue; fi
  ex=(); for pat in ${=extra}; do ex+=(--exclude="$pat"); done
  mkdir -p "$DEST_ROOT/$name"
  err="$LOG_DIR/last_$name.err"; : >"$err"; files=0; try=1
  while true; do
    out="$("$RSYNC" -a -W $DRY --stats --max-size=100m "${COMMON_EXCLUDES[@]}" "${ex[@]}" "$src" "$DEST_ROOT/$name/" 2>>"$err")"; rc=$?
    nf="$(print -r -- "$out" | awk -F': ' '/^Number of (regular )?files transferred/{gsub(/[^0-9]/,"",$2);print $2;exit}')"
    nb="$(print -r -- "$out" | awk -F': ' '/^Total transferred file size/{gsub(/[^0-9]/,"",$2);print $2;exit}')"
    files=$((files+${nf:-0})); TOTAL_BYTES=$((TOTAL_BYTES+${nb:-0}))
    (( rc == 0 || try >= TRIES )) && break
    print -r -- "# ${try}回目 rc${rc}。${RETRY_WAIT}秒待ってやり直す" >>"$err"
    sleep "$RETRY_WAIT"; try=$((try+1))
  done
  TOTAL_FILES=$((TOTAL_FILES+files)); again=""; (( try > 1 )) && again="再試行$((try-1))"
  case $rc in
    0) NOK=$((NOK+1)); DETAIL+=" ${name}=ok(${files})${again}";;
    23|24) NPART=$((NPART+1)); DETAIL+=" ${name}=部分(rc${rc},${files})${again}";;   # 24=写している間に元が消えた（一時ファイル等）
    *) NFAIL=$((NFAIL+1))
       # 最初の「error: <ファイル>: <理由>」から、ファイル名と理由の先頭語だけを取る（例: 001/MEMORY.md mmap）
       why="$(awk -F': ' '$2=="error" && NF>=4{r=$4; sub(/ .*/,"",r); print $3" "r; exit}' "$err" 2>/dev/null)"
       DETAIL+=" ${name}=失敗(rc${rc}${why:+:$why})${again}";;
  esac
done

if (( NFAIL > 0 )); then RESULT="FAIL"; elif (( NPART > 0 )); then RESULT="PARTIAL"; else RESULT="OK"; fi
[[ -n "$DRY" ]] && RESULT="DRY-$RESULT"
printf '%s | %s | 新規・更新 %s件 | %s MB | %s秒 |%s\n' "$STAMP" "$RESULT" "$TOTAL_FILES" "$((TOTAL_BYTES/1048576))" "$((SECONDS-T0))" "$DETAIL" >>"$LOG"
STATE="$LOG_DIR/notified_state"
if [[ "$RESULT" == "FAIL" ]]; then
  "$NOTIFY" "夜のOneDrive写しが失敗:${DETAIL}" 2>/dev/null && print -r -- fail >"$STATE"
  exit 1
fi
if [[ "$RESULT" == "OK" ]]; then
  last_notified="$(cat "$STATE" 2>/dev/null)"
  if [[ -z "$last_notified" ]]; then
    cutoff="$(date -v-8d '+%Y-%m-%d' 2>/dev/null || date -d '8 days ago' '+%Y-%m-%d')"
    awk -F' [|] ' -v c="$cutoff" '$2=="FAIL" && substr($1,1,10)>=c{f=1} END{exit !f}' "$LOG" && last_notified=fail
  fi
  if [[ "$last_notified" == "fail" ]]; then
    # 見出しは赤と同じ「夜のOneDrive写しが失敗」で始める（KPI の同じ信号の鍵になる）
    "$NOTIFY" --green "夜のOneDrive写しが失敗から戻った: 全部 ok（新規・更新 ${TOTAL_FILES}件）" 2>/dev/null \
      && print -r -- ok >"$STATE"
  fi
fi
exit 0
