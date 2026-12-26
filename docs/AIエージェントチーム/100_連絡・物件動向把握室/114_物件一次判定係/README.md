# 【運用確認】物件一次判定係 — 一目でわかる1枚

| 項目 | 内容 |
|---|---|
| 社員ID | **114**（AIエージェントチーム／100室） |
| 役割 | Grok調査後の A/B/C 振分と Slack カード（**調査そのものは Grok S1**） |
| 位置づけ | Grok=[Grok調査]作成 → **114=振分・#consult通知** → 人=Yes/No → **511=送信** |
| きっかけ | Grok取込後／毎日11:15／手動 |
| 報告 | B=`#consult`（要点＋詳細HTML表）、A/C=`#report` |
| Slack体裁 | コードブロック表は使わない（モバイル崩れ防止）。表は `/api/g/d/{deal}?s=…`（署名つき・期限14日。`scripts/jarvis_action_keys.py`） |
| 実行 | `jarvis_property_gate_degraded.py`（本線） |
| 正本 | [23_物件進行ゲート…](../../23_物件進行ゲート_Grok調査_20261012.md) |
| 上限時 | [24_次善策…](../../24_Jarvis上限時_物件進行ゲート_次善策_20261012.md) |
| 作業フロー | [flow.md](./flow.md) · [FlowForge](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_O1OMOoN2vkVf9SKLD9T_mvBy) |
| 指示 | [CLAUDE.md](./CLAUDE.md) |
| 今回の依頼 | [TASK.md](./TASK.md)（共通規格パイロット） |
| 検証 | [tests/checklist.md](./tests/checklist.md) |

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/114](https://jarvis-dashboard-amber.vercel.app/agent-team/114)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_O1OMOoN2vkVf9SKLD9T_mvBy](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_O1OMOoN2vkVf9SKLD9T_mvBy)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->


## 不具合の記録

- **2026-12-11 価格の先頭桁落ち**: Bカード「概要」の価格は `kurashift_re_deals.price_man` をそのまま出す。メール取込（`scripts/jarvis_kurashift_property_mail_match.py`）の旧式 `(\d{2,5})万` が「1,090万」を 90万と読み、保存値・戸建500万線（`jarvis_inquiry_sieve.py`）・117 のふるいにも効いていた。`parse_price_man` に直した（カンマ・億・全角対応、テスト `scripts/tests/test_kurashift_property_mail_price_parse_20261211.py`）。既存行の直しは `scripts/jarvis_kurashift_price_man_reparse.py`（既定 dry-run、`--apply` は本人了承後のみ）。
- **2026-12-26 価格を直した行に新着が当たらない（アイテム613）**: 上の直しは `price_man` だけを書き換え、保存済みの `property_fingerprint` は桁落ちの価格のまま残した。取込は保存値を優先して引くので、同じ物件の新しいメールが別の行になった（題名＋値段の予備の突き合わせは7日以内だけ）。取込と 117 の索引で、直しの印（`summary_json.price_man_reparse`）がある行の指紋を今の価格に読み替える（`current_fingerprint`）。保存値は 114 の判定記録・督促の鍵でもあるので書き換えていない。
- **2026-12-26 もう一度届いた物件が候補の一覧に上がらない（アイテム613）**: 新しいメールが既存の行に当たると行が増えないので、作成日で選ぶ「直近」に出なかった。取込は当たった行の `summary_json.last_mail_at` に最後にメールが届いた日時（UTC）を残し、画面は作成日・段階の日付・`last_mail_at` の新しいほうで選ぶ（`apps/trade-desk/lib/reDealRecent.ts`）。見送り・No・「進行中から外す」の行は上げない。status・段階・`updated_at` は変えない。受付終了・対象外で自動見送りになるメールでは `last_mail_at` を動かさない。
