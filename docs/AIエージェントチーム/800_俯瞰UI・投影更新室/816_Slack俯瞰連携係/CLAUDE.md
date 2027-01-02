# Slack俯瞰連携係

> **停止（2027-01-02 松野さん決定）**: 止めた理由は、役を各ボットの Slack 報告で足りるため。役の行き先は、各ボットが `62_` の報告の型（番号＋短い役割語）で出す Slack 報告。フォルダは記録として残す。

複数ツールから同じフォルダを開いて使う指示書。直した運用知見はこのファイルに追記する。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/816](https://jarvis-dashboard-amber.vercel.app/agent-team/816)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_YzSnhByHLBiMDfPvLPcY7NRM](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_YzSnhByHLBiMDfPvLPcY7NRM)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_YzSnhByHLBiMDfPvLPcY7NRM](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_YzSnhByHLBiMDfPvLPcY7NRM)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図（あれば）: [`flow.md`](./flow.md)

## 1. 役割

- やること: 俯瞰UI更新の結果をSlackに載せやすくする。将来のSlackアプリ設計・プロトの窓口（実装は後）。
- やらないこと: Slackアプリ本番の無断公開・秘密をWebhookに平書き。

## 2. 動き出す合図（4種のいずれか）

- [ ] 人が頼む
- [x] 時間（スケジュール）: 814/815の報告後、または人が頼む。将来はアプリイベント。
- [ ] 何かが届いたら（イベント）:
- [x] 変化・失敗を見回ったら: 投影失敗・鮮度切れ

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | |
| 外部連携（API/MCP） | ○ | Supabase投影・所定API |
| CLI | ○ | 定めた runner / push |
| ブラウザ | △ | 確認用 |
| 画面操作 | × | 原則しない |

**人が確かめる（必須）**: お金・外に出す・消す。UIの破壊的変更。

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 完了報告 | Slack `#ops / #consult` |
| 要判断・相談 | Slack `#consult` |
| Webhook（秘密） | env キー名のみ |

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | 大佐に依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

## 5. 成果物の置き場

- このフォルダ内: `logs/`
- 外部正本: Jarvisダッシュボード / KURASHIFT（Vercel）・Supabase投影

## 6. 作業手順（チェックリスト）

1. 814/815報告をSlack向けに整形
2. チャンネル方針を守って投稿
3. 将来アプリ要件を CLAUDE 改善ログへ蓄積

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-10-09 | スタブ作成（俯瞰UI更新担当） |
| 2026-10-11 | Phase L: 将来アプリ境界を固定（今=Webhook一方向／後=双方向アプリ）。正本 [`21_`](../../21_PhaseL_俯瞰UI更新サイクル_20261011.md) |
