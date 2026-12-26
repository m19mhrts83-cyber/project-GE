# 【停止】代行指揮枠切替係 — 一目でわかる1枚

- **AIオートメーション（FlowForge）**: [flow_whqVaN6KcGoUZnFpJKJjL7jN](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_whqVaN6KcGoUZnFpJKJjL7jN)

| 項目 | 内容 |
|---|---|
| 役割 | 枠切れの代行チェーン提案＋611の頻度減増案を承認経由で反映 |
| 合図 | 枠逼迫／611申し送り／人が頼む |
| 権限の境界 | 提案まで自動可／切替・頻度の本番変更＝人 |
| 報告 | Slack `#ops` |
| 相談 | Slack `#consult` |
| 指示書 | [CLAUDE.md](./CLAUDE.md) |
| フロー | [flow.md](./flow.md) |
| 連携 | [611 リソース制約要約係](../../600_リソース・家計室/611_リソース制約要約係/) |

詳細・チェックリストは `CLAUDE.md`。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/813](https://jarvis-dashboard-amber.vercel.app/agent-team/813)。flow.json はまだ（[`flow.md`](./flow.md) の図が今の正）
- FlowForge は移行期間の参考・読むだけ: [flow_whqVaN6KcGoUZnFpJKJjL7jN](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_whqVaN6KcGoUZnFpJKJjL7jN)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->
