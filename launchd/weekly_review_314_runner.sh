#!/bin/zsh
# 314 業務品質監査 — 週次の機械チェック（土曜 9:00）。判断・修正は 9:30 の Claude 定期タスク
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"
# gh は ~/bin にある（launchd の PATH には入らない）
export PATH="$HOME/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
set -a
# shellcheck disable=SC1091
source "$REPO_DIR/.env.jarvis_private"
set +a
PY="${JARVIS_PYTHON:-/Users/matsunomasaharu2/selenium_env/venv/bin/python}"
# 611 Cursor 使用量の自動取得（非公開 API。失敗しても 0 で返り、手入力値が残る）
# 11/21〜12/06 ログイン切れの失敗が >/dev/null で誰にも見えなかった。結果はログに残し、失敗（last_fetch_error）は毎日の 611 見張りが #ai-hub に出す
mkdir -p "$HOME/Library/Logs/jarvis_ai_usage"
"$PY" "$REPO_DIR/scripts/jarvis_cursor_usage_fetch.py" >>"$HOME/Library/Logs/jarvis_ai_usage/cursor_fetch.log" 2>&1 || echo "611 cursor_usage_fetch failed" >&2
# 611 AI 使用量の週次集計（相乗り。失敗しても 314 は止めない）
# --push: 個人 jarvis-dashboard の既存 metrics／sync_meta(ai_usage_weekly) に書く（2026-11-09 松野さん了承）
"$PY" "$REPO_DIR/scripts/jarvis_ai_usage_weekly.py" --push >/dev/null || echo "611 ai_usage_weekly failed" >&2
# 611 使用量の見張りの週の振り返り: 警告の件数・原因の多い順・直るまでの時間・繰り返し・直しの候補1〜3行（AI なし）
# 結果は sync_meta(ai_usage_watch_weekly)。警告があった週だけ #ai-hub に数行。失敗しても 314 は止めない
"$PY" "$REPO_DIR/scripts/jarvis_ai_usage_watch.py" --weekly --push --post >>"$HOME/Library/Logs/jarvis_ai_usage/watch.log" 2>&1 || echo "611 ai_usage_watch weekly failed" >&2
# ループウェア: 判断ログを機械で束ね、ルール候補（最大3件）を loopware「今週の学び」に置く（AI なし・失敗しても続ける）
mkdir -p "$REPO_DIR/.jarvis_state/loopware"
"$PY" "$REPO_DIR/scripts/jarvis_loopware_weekly.py" --publish \
  > "$REPO_DIR/.jarvis_state/loopware/weekly.md" 2>> "$REPO_DIR/.jarvis_state/loopware/weekly.err" || true
# 見張りファイルも更新（315 鮮度監視が weekly.published_at を見る）
"$PY" "$REPO_DIR/scripts/jarvis_loopware_status.py" >> "$REPO_DIR/.jarvis_state/loopware/weekly.err" 2>&1 || true
# AI社員・Grok Bot の週次稼働（起動・実働・件数・失敗・Slack 報告・Grok の成果物メール）。AI なし・失敗しても 314 は止めない
# 結果は metrics／sync_meta(agent_weekly_activity) → ダッシュ /agent-team「週次稼働」、314 の Slack に数行足す
"$PY" "$REPO_DIR/scripts/jarvis_agent_weekly_activity.py" --push >/dev/null || echo "agent_weekly_activity failed" >&2
# AI社員の段階（設計中→運用確認→運用）の上げる／戻す提案。週次稼働と判断ログから作り /review「AI社員の段階」に置く（AI なし）
# 決めるのは松野さん（理由つきで owner_decisions surface=agent_stage）。採用分の registry 反映は 9:30 の 314 点検（--apply --commit）
"$PY" "$REPO_DIR/scripts/jarvis_agent_stage_review.py" --push >/dev/null || echo "agent_stage_review failed" >&2
# 4者の交代（代行）の振り返り: 回数・理由の多い順・同じ理由の繰り返し・改善の候補1〜3行（AI なし）
# 結果は sync_meta(agent_handoff_weekly)・metrics(agent_handoffs_weekly) → ダッシュ /agent-handoffs。失敗しても 314 は止めない
"$PY" "$REPO_DIR/scripts/agent_handoff_weekly.py" --push >/dev/null || echo "agent_handoff_weekly failed" >&2
exec "$PY" "$REPO_DIR/scripts/jarvis_weekly_review_314.py" --post
