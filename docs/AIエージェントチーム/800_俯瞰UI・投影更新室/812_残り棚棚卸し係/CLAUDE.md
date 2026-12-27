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

- やること: 終わっていないタスク（Todoist）と残り棚の md を読み、止まっている理由・優先度の案・閉じ確認と督促の候補をまとめる（読むだけの試運転）。
- やらないこと: タスクを閉じる・更新する・送る。毎日の仕分けと週の整理は 318 Todoist消化係の役目（分担は flow.json の Q1 で未決）。

## 2. 動き出す合図（4種のいずれか）

- [x] 人が頼む（今はこれだけ。定時は未決＝Q2）
- [ ] 時間（スケジュール）: （例: 毎朝9時）
- [ ] 何かが届いたら（イベント）:
- [ ] 変化・失敗を見回ったら:

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | |
| 外部連携（API/MCP） | ○ | Todoist を読むだけ（GET） |
| CLI | ○ | 試運転スクリプト |
| ブラウザ | × | |
| 画面操作 | × | |

**人が確かめる（必須）**: お金・外に出す・消す。タスクを閉じる・保留を続ける・優先度。

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 完了報告 | Slack `#report` または `#ops`（体による） |
| 要判断・相談 | Slack `#consult` |
| Webhook（秘密） | env キー名のみ記す（URLは書かない）: `SLACK_WEBHOOK_…` |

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
- 未決の問い Q1〜Q5: [`flow.md`](./flow.md)

## 6. 作業手順（試運転・読むだけ）

```bash
cd ~/git-repos
set -a && source .env.jarvis_private && set +a
python3 scripts/jarvis_shelf_inventory_812.py trial              # Todoist と残り棚の md を読む
python3 scripts/jarvis_shelf_inventory_812.py trial --no-remote  # 問い合わせない（partial になる）
python3 scripts/jarvis_shelf_inventory_812.py trial --sample     # 架空の値
python3 scripts/jarvis_shelf_inventory_812.py status
python3 -m unittest scripts/tests/test_shelf_inventory_812.py
```

- 読めない所は **partial**（OK にしない）。何も読めなければ failed（終了コード1）。
- 停止: `JARVIS_SHELF_TRIAL_812_DISABLE=1`。`--apply`・`--post` は無い。
- 停滞30日・閉じ確認90日・期限7日以内は仮置き（Q3）。
- 題名入りの下書きは、リポ・PR・外部 AI に貼らない。

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-12-27 | 読むだけの試運転 `jarvis_shelf_inventory_812.py` とテストを追加。flow.json を実物で埋め直し（Q1〜Q5 未決） |
