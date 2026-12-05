# 【設計中】物件買進め確認係 — 一目でわかる1枚

- **AIオートメーション（FlowForge）**: [flow_RM18Xwo_pNXzMLpYwB9mU-pM](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_RM18Xwo_pNXzMLpYwB9mU-pM)

| 項目 | 内容 |
|---|---|
| ID | `113` |
| 役割 | #deal-active を KURASHIFT の写しとして棚卸し（載せる・聞く・閉じる） |
| 合図 | 時間／KURASHIFT進捗 |
| 権限の境界 | 読む＝自動可／外に出す・消す・金＝人 |
| 報告 | Slack `#report` |
| 相談 | Slack `#consult` |
| 指示書 | [CLAUDE.md](./CLAUDE.md) |
| フロー | [flow.md](./flow.md) |
| 状態 | 設計中（flow.md 初版 2026-11-05） |

出典: Agent Team Builder「物件と連絡の見守り隊」／更新 2026-11-05

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/113](https://jarvis-dashboard-amber.vercel.app/agent-team/113)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_RM18Xwo_pNXzMLpYwB9mU-pM](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_RM18Xwo_pNXzMLpYwB9mU-pM)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

