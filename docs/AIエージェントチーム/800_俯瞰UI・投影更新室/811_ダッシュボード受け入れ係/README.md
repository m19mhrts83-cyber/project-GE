# 【運用】ダッシュボード受け入れ係 — 一目でわかる1枚

- **AIオートメーション（FlowForge）**: [flow_ju7-AkIAiaWd0Wustr5WjV-R](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_ju7-AkIAiaWd0Wustr5WjV-R)

| 項目 | 内容 |
|---|---|
| 役割 | 画面が元のデータと合っているかの点検（読むだけ・運用） |
| 合図 | 毎日17:45（launchd・時刻は仮置き）／頼まれた時 |
| 権限の境界 | 読む＝自動可／外に出す・消す・金＝人 |
| 報告 | 記録だけ（Slack `#ops` はまだ入れていない） |
| 相談 | Slack `#consult` |
| 指示書 | [CLAUDE.md](./CLAUDE.md) |
| フロー | [flow.md](./flow.md) |

詳細・チェックリストは `CLAUDE.md`。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/811](https://jarvis-dashboard-amber.vercel.app/agent-team/811)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_ju7-AkIAiaWd0Wustr5WjV-R](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_ju7-AkIAiaWd0Wustr5WjV-R)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->
