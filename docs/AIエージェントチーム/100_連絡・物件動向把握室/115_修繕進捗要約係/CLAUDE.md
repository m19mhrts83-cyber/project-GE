# 修繕進捗要約係

ビルダー「物件と連絡の見守り隊」由来の**候補**。手順・権限・報告を埋めてから Flowforge／運用に進む。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/115](https://jarvis-dashboard-amber.vercel.app/agent-team/115)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_8Oz3uZqP3nmvAm9-3S4MjiaR](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_8Oz3uZqP3nmvAm9-3S4MjiaR)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_8Oz3uZqP3nmvAm9-3S4MjiaR](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_8Oz3uZqP3nmvAm9-3S4MjiaR)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図（あれば）: [`flow.md`](./flow.md)

## 1. 役割

- やること: （ビルダー上の担当をここに具体化）
- やらないこと: 了承なしの対外送信・秘密の再掲・勝手な完了 close

## 2. 動き出す合図

- 目安: パートナー確認ついで
- [ ] 人が頼む
- [ ] 時間
- [ ] 何かが届いたら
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
| 2026-10-09 | ビルダー構成に合わせ候補フォルダ作成（ID 115） |

## 人に渡す時に変える所

書き方の手本: [`docs/人に渡せる作り_書き方の手本_20261212.md`](../../../人に渡せる作り_書き方の手本_20261212.md)。値はここに書かない。変数の名前は [`config/personal.example.env`](../../../../config/personal.example.env) の「100室」の段。115 は候補で、この係のためのスクリプト・設定・launchd・GHA はまだ無い（`scripts/`・`config/` は README だけ。115 自身が持つ個人の値は無い）。

- 報告先の Slack … `#report`／`#consult` の Webhook（`SLACK_WEBHOOK_AI_TEAM_REPORT`／`_CONSULT`）。値は Secret
- 未確認: 何を読んで修繕の進み具合を要約するか（合図は「パートナー確認ついで」。読む先が 111 のやり取り正本なら `YORITOORI_BASE_PATH` が変える所になる）。実装時にこの節へ足す

## 入れる物の一覧

- 115 専用に入れる物: まだ無い（候補段階）
- 未確認: 読む先・定時（GHA か launchd か）が決まるまで書けない。決まったら 111 の同じ節に合わせて足す
- Slack の Webhook（Secret 名は上の「変える所」）
