#!/bin/zsh
# 神大家AIナビ 申込シートの取り込み（案A・12/9）。launchd は毎時 :05 に起こす（install_…、12/21 松野さん）。
# 取り込むのは 2027-01-15 までは毎時、1/16 からは毎日1回（下の HOURLY_UNTIL）。眠っていた間は起きたときに1回。
# 退会/未払いの停止は、ここで反映した qa_application_entries を raimo-auth が読んで決める。
# 取り込みの後に、承認待ちの人を照らして自動承認する（kamiooya_application_auto_approve.py、12/21）。
# モードは plist（install スクリプトが書く。既定 on）の KAMIOOYA_APPLICATION_AUTO_APPROVE。plist に無ければ .env.jarvis_private の同じ名前（off / dry-run / on。無ければ dry-run＝承認もメールもしない）。
# ~/git-repos の main は未コミットの変更で遅れることがあるので使わない。
# 申込シート取り込み専用の worktree（origin/main を追う）を毎回 fetch → origin/main に切り替えてから実行する。
# ログには件数と成功・失敗だけを書く（名前・会員番号・メールは kamiooya_application_sync.py 自体が出さない）。
# 2回続けて失敗したら Slack #ops に1回知らせる（成功したら数え直し）。
#
# 実行中に worktree を切り替えるので、本文は関数にまとめて先に全部読み込ませる。
set -uo pipefail

main() {
  local MAIN_REPO="${HOME}/git-repos"
  local WT="${KAMIOOYA_APPLICATION_WT:-${HOME}/.jarvis_worktrees/kamiooya-application}"
  local LOG_DIR="${HOME}/Library/Logs/kamiooya_application_sync"
  local STATE="${LOG_DIR}/state.json"
  local LOG="${LOG_DIR}/sync.log"
  local PY="${JARVIS_PYTHON:-${HOME}/selenium_env/venv/bin/python}"
  mkdir -p "$LOG_DIR"
  export PATH="${HOME}/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"

  [[ "${KAMIOOYA_APPLICATION_SYNC_DISABLE:-0}" == "1" ]] && { echo "$(date '+%F %T') disabled" >>"$LOG"; return 0; }

  # 毎時の取り込みは HOURLY_UNTIL（既定 2027-01-15、JST）まで。翌日からは毎日1回に戻る（12/21 松野さん。launchd は毎時のまま、
  # 人が入れ替えなくても切り替わる）。毎日1回の間は「その日に成功済みなら何もしない」＝0:05 の回が取り込み、
  # 0:05 に眠っていた日は起きた後の最初の回が取り込む（今までの毎日 0:05＋起動時と同じ）。
  local today; today="$(TZ=Asia/Tokyo date +%F)"
  local hour; hour="$(TZ=Asia/Tokyo date +%FT%H)"
  local hourly_until="${KAMIOOYA_APPLICATION_SYNC_HOURLY_UNTIL:-2027-01-15}"
  if [[ "${1:-}" != "--force" && -f "$STATE" ]]; then
    if [[ "$today" > "$hourly_until" ]]; then
      # 毎日1回: 成功済みの日は記録も残さず抜ける（毎時起動のたびにログが増えないように）
      grep -q "\"last_success_date\": \"${today}\"" "$STATE" && return 0
    elif grep -q "\"last_success_hour\": \"${hour}\"" "$STATE"; then
      # 毎時: 同じ時間帯（JST の時）に成功済みなら何もしない（RunAtLoad と定時の二重起動よけ）
      echo "$(date '+%F %T') skip: この時間の分は成功済み" >>"$LOG"
      return 0
    fi
  fi

  # 専用 worktree を用意して origin/main に合わせる
  if [[ ! -e "${WT}/.git" ]]; then
    mkdir -p "$(dirname "$WT")"
    git -C "$MAIN_REPO" worktree prune >/dev/null 2>&1 || true
    git -C "$MAIN_REPO" fetch -q origin main
    git -C "$MAIN_REPO" worktree add -q --detach "$WT" origin/main
  fi
  local tries=0 ok_git=0
  while (( tries < 4 )); do
    if git -C "$WT" fetch -q origin main && git -C "$WT" checkout -q -f --detach origin/main; then ok_git=1; break; fi
    tries=$((tries + 1)); sleep $((2 ** tries))
  done

  local rc=1 out="" attempt
  if (( ok_git )); then
    # Google 側の一時的な 5xx（Authentication backend unavailable など）に備えて最大3回
    for attempt in 1 2 3; do
      out="$(cd "$WT" && "$PY" scripts/kamiooya_application_sync.py 2>&1 | grep -vE 'FutureWarning|warnings.warn' | tail -4)"
      if echo "$out" | grep -q "反映しました"; then rc=0; break; fi
      sleep $((attempt * 30))
    done
  else
    out="git fetch/checkout に失敗"
  fi

  local count; count="$(echo "$out" | grep -oE '申込シート: [0-9]+ 件' | head -1)"
  # 自動承認の件数の行（件数だけ。名前・メール・番号は出ない）
  local auto; auto="$(echo "$out" | grep -E '^自動承認' | tail -1 | cut -c1-400)"
  # 登録人数の記録（12/27）。残せなかった時だけログに書く
  local reg; reg="$(echo "$out" | grep -E '^登録人数の記録( 失敗|: 表がまだ無い)' | tail -1 | cut -c1-160)"
  local head; head="$(git -C "$WT" rev-parse --short HEAD 2>/dev/null || echo '?')"
  local fails=0
  if [[ -f "$STATE" ]]; then
    fails="$(grep -oE '"consecutive_failures": [0-9]+' "$STATE" | grep -oE '[0-9]+$' || echo 0)"
  fi
  local last_ok=""
  [[ -f "$STATE" ]] && last_ok="$(grep -oE '"last_success_date": "[0-9-]*"' "$STATE" | grep -oE '[0-9]{4}-[0-9]{2}-[0-9]{2}' || true)"
  local auto_alerted=""
  [[ -f "$STATE" ]] && auto_alerted="$(grep -oE '"auto_fail_alerted": "[0-9-]*"' "$STATE" | grep -oE '[0-9]{4}-[0-9]{2}-[0-9]{2}' || true)"

  if (( rc == 0 )); then
    echo "$(date '+%F %T') OK ${count} (main ${head})${auto:+ ${auto}}${reg:+ ${reg}}" >>"$LOG"
    # 自動承認だけ失敗（取り込みは成功）→ #ops に1日1回
    if [[ "$auto" == 自動承認\ 失敗* && "$auto_alerted" != "$today" ]]; then
      # --agent は付けない（下の取り込み失敗の知らせと同じ理由: WT が古いままだと知らせが落ちる。無指定は 000 の名前）
      emulate -R sh -c "set -a; . '${MAIN_REPO}/.env.jarvis_private'; set +a" 2>/dev/null || true
      "$PY" "${WT}/scripts/jarvis_slack_webhook_post.py" --channel ops --text \
"【ops】神大家AIナビ 申込シートの自動承認が失敗
判定: 🟡 取り込みは成功・承認待ちは運営の手動承認で進む
ログ: ~/Library/Logs/kamiooya_application_sync/sync.log" >/dev/null 2>&1 || true
      auto_alerted="$today"
    fi
    printf '{"last_success_date": "%s", "last_success_hour": "%s", "consecutive_failures": 0, "auto_fail_alerted": "%s"}\n' "$today" "$hour" "$auto_alerted" >"$STATE"
  else
    fails=$((fails + 1))
    # エラーの最後の1行だけ残す（シートの中身は含まれない）
    local why; why="$(echo "$out" | tail -1 | cut -c1-160)"
    echo "$(date '+%F %T') FAIL #${fails} (main ${head}) ${why}" >>"$LOG"
    printf '{"last_success_date": "%s", "consecutive_failures": %d, "auto_fail_alerted": "%s"}\n' "$last_ok" "$fails" "$auto_alerted" >"$STATE"
    if (( fails == 2 )); then
      # --agent は付けない（WT が古いままだと知らせが落ちる。無指定は 000 の名前）
      emulate -R sh -c "set -a; . '${MAIN_REPO}/.env.jarvis_private'; set +a" 2>/dev/null || true
      "$PY" "${WT}/scripts/jarvis_slack_webhook_post.py" --channel ops --text \
"【ops】神大家AIナビ 申込シートの取り込みが2回続けて失敗
判定: 🔴 自動承認・停止は前回の内容のまま（最後の成功 ${last_ok:-不明}）
ログ: ~/Library/Logs/kamiooya_application_sync/sync.log" >/dev/null 2>&1 || true
    fi
  fi
  return $rc
}

main "$@"
exit $?
