# 物件買進め確認係

Slack `#deal-active` を KURASHIFT の写しとして棚卸しする係（2026-11-05 松野さん承認、設計中）。詳細は [`flow.md`](./flow.md)。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/113](https://jarvis-dashboard-amber.vercel.app/agent-team/113)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_RM18Xwo_pNXzMLpYwB9mU-pM](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_RM18Xwo_pNXzMLpYwB9mU-pM)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_RM18Xwo_pNXzMLpYwB9mU-pM](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_RM18Xwo_pNXzMLpYwB9mU-pM)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図（あれば）: [`flow.md`](./flow.md)

## 1. 役割

- やること: KURASHIFT で内見候補以上の案件を #deal-active に1案件1スレッドで載せる・段階変更で書き換える・14日動きなしを月曜朝に「どうしますか？」で聞く・休眠表示・松野さんが閉じた案件を7日後に削除
- やらないこと: 了承なしの対外送信・秘密の再掲・勝手な完了 close

## 2. 動き出す合図

- 目安: 時間／KURASHIFT進捗
- [x] 人が頼む（「deal-active 整理して」）
- [x] 時間（毎朝の見回り・月曜朝の確認）
- [x] 何かが届いたら（Slack ボタン）
- [ ] 変化・失敗を見回ったら

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | |
| 外部連携（API/MCP） | △ | |
| CLI | △ | |
| ブラウザ | △ | |
| 画面操作 | × | 送信・課金は人 |

**人が確かめる**: 外に出す・金・削除。

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 完了報告 | Slack `#report` |
| 要判断 | Slack `#consult` |

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | Jarvisに依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

## 5. 成果物の置き場

- このフォルダ: `logs/`
- 外部正本: （OneDrive / git-repos — 実装時に記入）

## 6. 作業手順（チェックリスト）

1. 対象データを読む
2. 手順どおり処理（未定義なら止めて `#consult`）
3. Slack に報告

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-10-09 | ビルダー構成に合わせ候補フォルダ作成（ID 113） |
| 2026-11-05 | #deal-active 棚卸し＋KURASHIFT連携を担当に決定。flow.md に4点の型を記入 |
| 2026-11-06 | 実装①: `scripts/kurashift_deal_active_113.py`＋GHA `deal-active-113.yml`（手動・既定ドライラン） |
| 2026-11-07 | 実装②: 月曜の「どうしますか？」カード（続ける／保留／見送り／完了）＋ consult-action の `d113:` 受け口 |
| 2026-11-09 | 実装③: クローズ表示→7日後削除（Bot の投稿のみ）・休眠・手作業スレッドの紐付け（`config/deal_active_113_manual.yaml`） |
