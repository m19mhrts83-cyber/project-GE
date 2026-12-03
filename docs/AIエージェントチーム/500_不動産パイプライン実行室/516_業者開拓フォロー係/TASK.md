# TASK — 516 業者開拓フォロー係

## 2026-12-04 業者返信の全文表示・やり取りフォルダ・スレッド表示

| 項目 | 値 |
|---|---|
| task_id | vendor-reply-fulltext-thread-20261204 |
| executor | claude（Miss Lemon・Orca worker） |
| status | PR レビュー待ち |
| 依頼 | 松野さん #consult「業者開拓で到来したメールは Slack で全文表示／3回応答したらパートナーやり取りにフォルダ新設しスレッド形式で／ダッシュボードでもスレッド形式で」 |

- [x] Slack `#consult` の業者返信カードを全文表示（引用・署名は省略、長文は分割）
- [x] 松野さんの返信が しきい値（既定3）回 で OneDrive `26_パートナー社への相談/V_<業者名>/5.やり取り.md` を新設・以後追記
- [x] ダッシュボード `/mail/[id]` に「この業者とのやり取り（スレッド）」（/partners/[name] と同じ表示）
- [ ] マージ後、Mac main 追従と翌朝の取込ログ（`# thread folder:`）確認
- 決めたことは [`flow.md`](flow.md)「業者返信の全文表示とやり取りフォルダ」。

---


規格: [`30_共通Agentフォルダ規格_BCP`](../../30_共通Agentフォルダ規格_BCP_20261017.md)

| 項目 | 値 |
|---|---|
| task_id | incident-vendor-reply-misfire-20261029 |
| agent_id | 516 |
| executor | codex |
| status | running |
| started_at | 2026-10-29 09:06 JST |
| finished_at | |

## 依頼

10/29 05:08頃、estate Gmailから承認なしの業者返信2通が送信された原因を特定し、同じ経路で再発しないよう停止・修正・検証する。AIハブの報告を起点とし、追加の対外送信は行わない。

## 完了条件

- [ ] 05:08の実行経路と誤宛先の原因がログ・コードで説明できる
- [ ] GETやプレビュー取得だけでは送信・skipされない
- [ ] noreply／Google自動通知を業者返信候補から除外する
- [ ] 回帰テストと `jarvis-dashboard` build を通す
- [ ] 正本とJarvis向けローカル引き継ぎを更新する

## 成果物

- 調査中。Slackへの事故報告・お詫び・訂正投稿は松野さんの明示了承がないため実施しない。

## メモ・障害

- 
