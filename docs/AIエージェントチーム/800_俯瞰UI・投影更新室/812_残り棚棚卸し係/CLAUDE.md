# 残り棚棚卸し係

複数ツール（Claude Code / Cursor / Codex / ChatGPT Work 等）から同じフォルダを開いて使う指示書。  
直した運用知見は**このファイルに追記**する（チャットだけの修正にしない）。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/812](https://jarvis-dashboard-amber.vercel.app/agent-team/812)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_Bg6KgS6OkPTWMeQZ1DnJLf59](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_Bg6KgS6OkPTWMeQZ1DnJLf59)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_Bg6KgS6OkPTWMeQZ1DnJLf59](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_Bg6KgS6OkPTWMeQZ1DnJLf59)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図（あれば）: [`flow.md`](./flow.md)

## 1. 役割

- やること: 終わっていないタスク（Todoist）と残り棚の md を読み、止まっている理由・優先度の案・閉じ確認と督促の候補をまとめる（運用・報告のみ）。
- やらないこと: タスクを閉じる・更新する。毎日の仕分けと週の整理は 318 Todoist消化係の役目（Q1=A確定）。

## 2. 動き出す合図（4種のいずれか）

- [x] 人が頼む（手動も可）
- [x] 時間: 毎週土曜の朝（Q2=B）。09:00 JSTを提案・大佐がマージ後にOrca定時を登録
- [ ] 何かが届いたら（イベント）:
- [ ] 変化・失敗を見回ったら:

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | |
| 外部連携（API/MCP） | ○ | Todoist を読むだけ（GET） |
| CLI | ○ | run（運用）／run --dry-run（送信なし） |
| ブラウザ | × | |
| 画面操作 | × | |

**人が確かめる（必須）**: お金・外に出す・消す。タスクを閉じる・保留を続ける・優先度。

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 完了報告 | Slack `#ops` に件数と閉じ確認候補の題名（最大10件）を週1通 |
| 要判断・相談 | Slack `#consult` |
| Webhook（秘密） | env キー名のみ記す（URLは書かない）: `SLACK_WEBHOOK_AI_TEAM_OPS` |

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | Jarvisに依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

## 5. 成果物の置き場

- `~/.jarvis_state/812/`（trial.log・runs/・latest.json は件数と id だけ。題名入りの下書きは reports/。リポの外）
- 回答済みの Q1〜Q5: [`flow.md`](./flow.md)

## 6. 作業手順（運用・Q1〜Q5確定）

```bash
cd ~/git-repos
~/selenium_env/venv/bin/python scripts/jarvis_shelf_inventory_812.py run --dry-run
~/selenium_env/venv/bin/python scripts/jarvis_shelf_inventory_812.py run  # 本番（今回は実行しない）
~/selenium_env/venv/bin/python scripts/jarvis_shelf_inventory_812.py trial --sample
~/selenium_env/venv/bin/python scripts/jarvis_shelf_inventory_812.py status
~/selenium_env/venv/bin/python -m unittest scripts/tests/test_shelf_inventory_812.py
```

- 正本 `~/git-repos/.env.jarvis_private` を値の出力・シェル実行なしで読む。既存環境変数を優先する。
- `TODOIST_API_TOKEN` と、レーンにより `TODOIST_API_TOKEN_OWNER` が必要。足りなければ「トークンなし」で通信前に failed（終了1）。API の読取失敗とは区別する。
- 読めない物があると partial（終了1）。何も読めなければ failed。取得分での報告には読取不全と明記する。
- Q1=A 報告だけ（更新・closeは寿限無・318）、Q2=B 土曜朝、Q3=B 停滞30日・閉じ確認90日、Q4=B #opsへ件数と題名10件まで、Q5=A Todoist＋残り棚md。
- 停止: `JARVIS_SHELF_TRIAL_812_DISABLE=1`。dry-run・sample・no-remote は投稿しない。
- 前週と同じでも毎週1通（暫定）。同じISO週は投稿印で省略。実行ロックで同時起動を防ぐ。#ops Webhook未設定なら他チャンネルへ出さず失敗にする。
- 題名入りの `.md`／`.slack.txt` は `~/.jarvis_state/812/reports/`（権限600）だけ。公開リポ・PR・外部AIに貼らない。
- 定時案は土曜09:00 JST。登録は大佐がマージ後に行う。本PRでは隊長のホーム・定時に触らない。

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-12-27 | 読むだけの試運転 `jarvis_shelf_inventory_812.py` とテストを追加。flow.json を実物で埋め直し（Q1〜Q5 未決） |
| 2026-12-29 | Q1〜Q5おすすめを松野さんが採用。運用口・環境読取・トークン不足停止・週1通#ops本文・テストを追加。定時未登録、本番投稿は未実施 |
