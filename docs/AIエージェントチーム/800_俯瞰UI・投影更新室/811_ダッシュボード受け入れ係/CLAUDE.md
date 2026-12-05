# ダッシュボード受け入れ係

複数ツール（Claude Code / Cursor / Codex / ChatGPT Work 等）から同じフォルダを開いて使う指示書。  
直した運用知見は**このファイルに追記**する（チャットだけの修正にしない）。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/811](https://jarvis-dashboard-amber.vercel.app/agent-team/811)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_ju7-AkIAiaWd0Wustr5WjV-R](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_ju7-AkIAiaWd0Wustr5WjV-R)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_ju7-AkIAiaWd0Wustr5WjV-R](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_ju7-AkIAiaWd0Wustr5WjV-R)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図（あれば）: [`flow.md`](./flow.md)

## 1. 役割

- やること:
- やらないこと:

## 2. 動き出す合図（4種のいずれか）

- [ ] 人が頼む
- [ ] 時間（スケジュール）: （例: 毎朝9時）
- [ ] 何かが届いたら（イベント）:
- [ ] 変化・失敗を見回ったら:

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | | |
| 外部連携（API/MCP） | | |
| CLI | | |
| ブラウザ | | |
| 画面操作 | | |

**人が確かめる（必須）**: お金・外に出す・消す。その他:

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

- このフォルダ内: `logs/` など
- 外部正本: （OneDrive / git-repos パス）

## 6. 作業手順（チェックリスト）

1.
2.
3. 報告を Slack に送る

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| | |
