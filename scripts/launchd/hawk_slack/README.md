# ホーク Slack リスナーの常駐（launchd）

専用 Slack アプリ「Grok・ホーク」（Socket Mode）の @メンション受付。正本の説明は
`docs/AIエージェントチーム/17_Grok定型報告_Slack_20261010.md`「ホーク名義の投稿」。

**この README の手順を実行するまでは常駐しません（repo にはロードしていません）。**

## 入れ方（松野さんのターミナル）

1. 依存: `~/selenium_env/venv/bin/pip install slack_bolt`
2. トークン2本をキーチェーンへ（値は自分で貼る。履歴に残さないため `-w` を末尾にして対話入力）:
   ```
   security add-generic-password -a "$USER" -s slack-hawk-bot-token -w
   security add-generic-password -a "$USER" -s slack-hawk-app-token -w
   ```
   `xoxb-…`（Bot User OAuth Token）と `xapp-…`（App-Level Token, connections:write）。
3. 確認: `~/selenium_env/venv/bin/python ~/git-repos/scripts/hawk_slack_listener.py --check`
4. ログ置き場: `mkdir -p ~/Library/Logs/hawk_slack`
5. plist を置いて読み込む:
   ```
   cp ~/git-repos/scripts/launchd/hawk_slack/co.workstyle.hawk-slack-listener.plist ~/Library/LaunchAgents/
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/co.workstyle.hawk-slack-listener.plist
   ```
6. 止める: `launchctl bootout gui/$(id -u)/co.workstyle.hawk-slack-listener`

## 補足
- トークンが無いと起動時に1行出して終了（launchd は30秒おきに再試行）。
- キュー: `~/Library/Logs/hawk_slack/queue.jsonl`。ホークへ渡す口は `hand_off_to_hawk()`（未決・今は積むだけ）。
- bot をチャンネルへ招待しておくこと（ai-hub / report / consult / ops）。
