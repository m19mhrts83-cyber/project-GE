# 【運用】Jarvisダッシュボード更新係 — 一目でわかる1枚

- **AIオートメーション（FlowForge）**: [flow_wkFbA0v6bq3ouq9dmpX-cxc1](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_wkFbA0v6bq3ouq9dmpX-cxc1)

| 項目 | 内容 |
|---|---|
| 役割 | ダッシュボードの投影を更新し、古くならないか見張る |
| 合図 | 毎日 12:30（Mac）＋毎朝 07:00（外側の番人） |
| 権限の境界 | 読む＝自動可／外に出す・消す・金＝人 |
| 報告 | 異常の時だけ Slack `#ops` |
| 相談 | Slack `#consult` |
| 指示書 | [CLAUDE.md](./CLAUDE.md) |
| フロー | [flow.md](./flow.md) |

詳細・チェックリストは `CLAUDE.md`。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/814](https://jarvis-dashboard-amber.vercel.app/agent-team/814)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_wkFbA0v6bq3ouq9dmpX-cxc1](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_wkFbA0v6bq3ouq9dmpX-cxc1)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->
