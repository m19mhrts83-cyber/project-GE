#!/bin/zsh
# 314 業務品質監査 — 週次の機械チェック（土曜 9:00）。判断・修正は 9:30 の Claude 定期タスク
#
# 何をする: 次の Python を順に1回ずつ呼ぶ（どれも AI なし）。最後の 314 点検以外は失敗しても止めない。
#   1. scripts/jarvis_cursor_usage_fetch.py            611 Cursor 使用量の自動取得（失敗しても 0 で返る）
#   2. scripts/jarvis_ai_usage_weekly.py --push        611 AI 使用量の週次集計
#   3. scripts/jarvis_ai_usage_watch.py --weekly --push --post   611 見張りの週の振り返り（警告があった週だけ #ai-hub）
#   4. scripts/jarvis_loopware_weekly.py --publish     ループウェア「今週の学び」の候補
#   4b. scripts/jarvis_owner_decisions_weekly.py --obsidian-dir …  ループウェアの週報を Obsidian に書き、Drive へ上げる（iPhone 用）。
#                                                     失敗した時だけ #ops に1行（scripts/jarvis_slack_webhook_post.py）
#   5. scripts/jarvis_loopware_status.py               見張りファイルの更新（315 鮮度監視が見る）
#   6. scripts/jarvis_agent_weekly_activity.py --push  AI社員・Grok Bot の週次稼働
#   7. scripts/jarvis_agent_stage_review.py --push     AI社員の段階の上げる／戻す提案
#   8. scripts/agent_handoff_weekly.py --push          4者の交代（代行）の振り返り
#   9. scripts/jarvis_weekly_review_314.py --post      314 の週次点検（終了コードはこれのまま）
#   各スクリプトの中身・投稿先は Python 側の先頭コメントが正本。
#
# 画面: 1 だけ Chrome を使う。普通の Chrome を専用プロフィール（<リポ>/.jarvis_state/cursor_usage_chrome/）で
#   --headless=new（画面なし）で起動し、Playwright で裏から読むだけ（Selenium は使わない・窓は出ない）。
#   ログインが切れた時だけ人が --login で画面ありのログインをし直す（このランナーからは呼ばない）。
#   2〜9 は画面・ロック解除を使わない。Python の既定が selenium_env の venv なのは Jarvis 共通の Python
#   （supabase・PyYAML・playwright 入り）をそこに置いているからで、Selenium は呼ばない。
# 秘密: Supabase・Slack などの鍵を、秘密の .env（二層の「共通」側＝リポ直下の .env.jarvis_private）から
#   環境変数として読む。値も読込時の出力もログに出さない。.env が無い時は何も呼ばずに分かりやすく止まる（終了コード 2）。
# いつ動く: 土曜 9:00（~/Library/LaunchAgents/com.matsunoma.jarvis.weekly-review-314.plist が引数なしで呼ぶ。
#   登録は launchd/install_weekly_review_314_launchd.sh。このランナーは登録を変えない）。
# ログ: 1 は <611 ログ置き場>/cursor_fetch.log、3 は同じ置き場の watch.log（既定 ~/Library/Logs/jarvis_ai_usage）。
#   4・4b・5 は <リポ>/.jarvis_state/loopware/weekly.md・decisions.md・weekly.err。それ以外と失敗の一行は plist の
#   ~/Library/Logs/jarvis_weekly_review_314/launchd.out.log / launchd.err.log。
#
# 要る設定（どれも省略時は従来どおりの動き）:
#   WEEKLY_REVIEW_314_ENV_FILE        秘密の .env。無ければ JARVIS_PRIVATE_ENV_FILE、それも無ければ <リポ>/.env.jarvis_private
#   WEEKLY_REVIEW_314_PYTHON          使う Python。無ければ JARVIS_PYTHON（従来の名前）、それも無ければ
#                                     $HOME/selenium_env/venv/bin/python。そこに実行できる Python が無ければ PATH の python3。
#                                     .env 側に書いても効く
#   WEEKLY_REVIEW_314_AI_USAGE_LOG_DIR  1・3 のログ置き場（既定: $HOME/Library/Logs/jarvis_ai_usage）
#   JARVIS_CHROME_BIN                 1 で使う Chrome（既定: /Applications/Google Chrome.app/…。Python 側が読む）
#   JARVIS_WEEKLY_REVIEW_314_DISABLE=1  9 の 314 点検だけ止める（Python 側が読む。1〜8 は動く）
#   WEEKLY_REVIEW_314_RUNNER_DRY_RUN=1  Python を起動せず、呼ぶコマンドだけ表示して 0 で終わる（何も書かない）
#   見本: config/weekly_review_314_runner.example.env
#
# 手で動かす（リポのどこからでも）:
#   WEEKLY_REVIEW_314_RUNNER_DRY_RUN=1 launchd/weekly_review_314_runner.sh   # 設定の確かめだけ（何も呼ばない）
#   launchd/weekly_review_314_runner.sh                                      # 本番と同じ（Supabase へ書く・Slack に出す）
#   314 点検だけ書かずに見る: <Python> scripts/jarvis_weekly_review_314.py --dry-run
# 止める: 9 だけなら JARVIS_WEEKLY_REVIEW_314_DISABLE=1 を .env.jarvis_private に書く。
#   定期実行ごと止めるのは launchctl bootout gui/$(id -u)/com.matsunoma.jarvis.weekly-review-314（人の判断で）。
# テスト: scripts/tests/test_weekly_review_314_runner.py
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"
# gh は ~/bin にある（launchd の PATH には入らない）
export PATH="$HOME/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"

ENV_FILE="${WEEKLY_REVIEW_314_ENV_FILE:-${JARVIS_PRIVATE_ENV_FILE:-${REPO_DIR}/.env.jarvis_private}}"
if [[ ! -f "$ENV_FILE" ]]; then
  echo "weekly_review_314_runner: 秘密の .env が無い: ${ENV_FILE}（WEEKLY_REVIEW_314_ENV_FILE か JARVIS_PRIVATE_ENV_FILE で指定）。何も呼ばずに止める" >&2
  exit 2
fi
# 値も読込時の出力もログに出さない
emulate -R sh -c "set -a; . '${ENV_FILE}'; set +a" >/dev/null 2>&1 || true

PY="${WEEKLY_REVIEW_314_PYTHON:-${JARVIS_PYTHON:-${HOME}/selenium_env/venv/bin/python}}"
[[ -x "$PY" ]] || PY="$(command -v python3 || true)"
if [[ -z "$PY" ]]; then
  echo "weekly_review_314_runner: Python が見つからない（WEEKLY_REVIEW_314_PYTHON か JARVIS_PYTHON で指定）" >&2
  exit 1
fi
AI_LOG_DIR="${WEEKLY_REVIEW_314_AI_USAGE_LOG_DIR:-${HOME}/Library/Logs/jarvis_ai_usage}"
LW_DIR="$REPO_DIR/.jarvis_state/loopware"
S="$REPO_DIR/scripts"
# 週報の置き場所（既定の Vault の中。ここだけ Drive へ上がる）
LW_NOTE_DIR="$HOME/Documents/500_Obsidian_r1/03_Literature Note(まとめノート)/仕事術・AI連携/ループウェア週次"

if [[ "${WEEKLY_REVIEW_314_RUNNER_DRY_RUN:-}" == "1" ]]; then
  echo "weekly_review_314_runner: dry-run（Python は起動しない）"
  echo "  env: ${ENV_FILE}（読込済み・値は出さない）"
  echo "  python: ${PY}"
  echo "  ai_usage_log: ${AI_LOG_DIR}  loopware: ${LW_DIR}"
  echo "  314 disable: ${JARVIS_WEEKLY_REVIEW_314_DISABLE:-0}"
  echo "  1: $PY $S/jarvis_cursor_usage_fetch.py"
  echo "  2: $PY $S/jarvis_ai_usage_weekly.py --push"
  echo "  3: $PY $S/jarvis_ai_usage_watch.py --weekly --push --post"
  echo "  4: $PY $S/jarvis_loopware_weekly.py --publish"
  echo "  4b: $PY $S/jarvis_owner_decisions_weekly.py --obsidian-dir $LW_NOTE_DIR --out $LW_DIR/decisions.md"
  echo "  5: $PY $S/jarvis_loopware_status.py"
  echo "  6: $PY $S/jarvis_agent_weekly_activity.py --push"
  echo "  7: $PY $S/jarvis_agent_stage_review.py --push"
  echo "  8: $PY $S/agent_handoff_weekly.py --push"
  echo "  9: $PY $S/jarvis_weekly_review_314.py --post"
  exit 0
fi

# 1. 611 Cursor 使用量の自動取得（非公開 API。失敗しても 0 で返り、手入力値が残る）
# 11/21〜12/06 ログイン切れの失敗が >/dev/null で誰にも見えなかった。結果はログに残し、失敗（last_fetch_error）は毎日の 611 見張りが #ai-hub に出す
mkdir -p "$AI_LOG_DIR"
"$PY" "$S/jarvis_cursor_usage_fetch.py" >>"$AI_LOG_DIR/cursor_fetch.log" 2>&1 || echo "611 cursor_usage_fetch failed" >&2
# 2. 611 AI 使用量の週次集計（相乗り。失敗しても 314 は止めない）
# --push: 個人 jarvis-dashboard の既存 metrics／sync_meta(ai_usage_weekly) に書く（2026-11-09 松野さん了承）
"$PY" "$S/jarvis_ai_usage_weekly.py" --push >/dev/null || echo "611 ai_usage_weekly failed" >&2
# 3. 611 使用量の見張りの週の振り返り: 警告の件数・原因の多い順・直るまでの時間・繰り返し・直しの候補1〜3行（AI なし）
# 結果は sync_meta(ai_usage_watch_weekly)。警告があった週だけ #ai-hub に数行。失敗しても 314 は止めない
"$PY" "$S/jarvis_ai_usage_watch.py" --weekly --push --post >>"$AI_LOG_DIR/watch.log" 2>&1 || echo "611 ai_usage_watch weekly failed" >&2
# 4. ループウェア: 判断ログを機械で束ね、ルール候補（最大3件）を loopware「今週の学び」に置く（AI なし・失敗しても続ける）
mkdir -p "$LW_DIR"
"$PY" "$S/jarvis_loopware_weekly.py" --publish \
  > "$LW_DIR/weekly.md" 2>> "$LW_DIR/weekly.err" || true
# 4b. ループウェアの週報: Obsidian の ループウェア週次/YYYY-Www.md に書き、続けて Drive へ上げる（AI なし・アイテム444）
# 失敗しても 314 は止めない。#ops に1行だけ出す（要らなくなったら下の post の2行を消せば戻る）
if ! "$PY" "$S/jarvis_owner_decisions_weekly.py" --obsidian-dir "$LW_NOTE_DIR" --out "$LW_DIR/decisions.md" \
  >> "$LW_DIR/weekly.err" 2>&1; then
  echo "loopware weekly note failed" >&2
  "$PY" "$S/jarvis_slack_webhook_post.py" --channel ops --agent 314 --signal off --no-fb-footer \
    --text "【ops】314 ループウェア週報を Obsidian か Drive に置けなかった。ログ: .jarvis_state/loopware/weekly.err" >/dev/null 2>&1 || true
fi
# 5. 見張りファイルも更新（315 鮮度監視が weekly.published_at を見る）
"$PY" "$S/jarvis_loopware_status.py" >> "$LW_DIR/weekly.err" 2>&1 || true
# 6. AI社員・Grok Bot の週次稼働（起動・実働・件数・失敗・Slack 報告・Grok の成果物メール）。AI なし・失敗しても 314 は止めない
# 結果は metrics／sync_meta(agent_weekly_activity) → ダッシュ /agent-team「週次稼働」、314 の Slack に数行足す
"$PY" "$S/jarvis_agent_weekly_activity.py" --push >/dev/null || echo "agent_weekly_activity failed" >&2
# 7. AI社員の段階（設計中→運用確認→運用）の上げる／戻す提案。週次稼働と判断ログから作り /review「AI社員の段階」に置く（AI なし）
# 決めるのは松野さん（理由つきで owner_decisions surface=agent_stage）。採用分の registry 反映は 9:30 の 314 点検（--apply --commit）
"$PY" "$S/jarvis_agent_stage_review.py" --push >/dev/null || echo "agent_stage_review failed" >&2
# 8. 4者の交代（代行）の振り返り: 回数・理由の多い順・同じ理由の繰り返し・改善の候補1〜3行（AI なし）
# 結果は sync_meta(agent_handoff_weekly)・metrics(agent_handoffs_weekly) → ダッシュ /agent-handoffs。失敗しても 314 は止めない
"$PY" "$S/agent_handoff_weekly.py" --push >/dev/null || echo "agent_handoff_weekly failed" >&2
# 9. 314 の週次点検（終了コードはこれのまま）
exec "$PY" "$S/jarvis_weekly_review_314.py" --post
