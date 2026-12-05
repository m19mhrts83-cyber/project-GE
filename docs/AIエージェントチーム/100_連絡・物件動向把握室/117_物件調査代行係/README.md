# 【設計中】物件調査代行係（117）

| 項目 | 内容 |
|---|---|
| 役割 | Grok の物件調査（S1）が枠切れで止まった日だけ、Orca が代わりに調べて 114 の手前へ渡す（BCP） |
| 状態 | 設計中（動かす仕組みはまだ無い） |
| 送信 | どこにもしない（問合せは 511 の決まりのまま） |
| 報告 | `#report`（担当の宣言・区別できない時は `#ai-hub`） |

- 指示書: [`CLAUDE.md`](./CLAUDE.md)
- フロー（正）: [`flow.md`](./flow.md)
- 依頼: [`TASK.md`](./TASK.md)

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/117](https://jarvis-dashboard-amber.vercel.app/agent-team/117)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_ImDyYxGnAiO8PZyhWPlHJwoY](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_ImDyYxGnAiO8PZyhWPlHJwoY)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

