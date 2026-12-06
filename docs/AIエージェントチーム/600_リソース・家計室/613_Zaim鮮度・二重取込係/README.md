# 【製作中】Zaim鮮度・二重取込係 — 一目でわかる1枚

- **AIオートメーション（FlowForge）**: [閲覧](https://flowforge-259747770348.asia-northeast1.run.app/share/v2D2xrS4Gm9bY0bP) · [編集](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_5GzzES3EaIqhlotG9IGGNXjF)

| 項目 | 内容 |
|---|---|
| 役割 | 銀行連携の鮮度・二重取込の安全直し・費目学習。開いたとき `/zaim` が整っている状態へ |
| 合図 | 火金 09:00（鮮度）／毎日 12:00（CSV＋学習）／GHA check／「今すぐ更新」／会話 |
| 権限の境界 | check・学習・高確信度 apply＝自動可／OTP不可・曖昧費目・suppress＝人 |
| 報告 | 異常時 Slack `#ops`。平常は `/zaim` のみ |
| 相談 | Slack `#consult`（閾値・口座方針） |
| 隣係 | 612 年会費／611 AI枠／316 メトリクス分析 |
| 指示書 | [CLAUDE.md](./CLAUDE.md) |
| フロー | [flow.md](./flow.md) |

候補（指示書充填済・2026-10-14）。FlowForge の作り込みは別チャット。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/613](https://jarvis-dashboard-amber.vercel.app/agent-team/613)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_5GzzES3EaIqhlotG9IGGNXjF](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_5GzzES3EaIqhlotG9IGGNXjF)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

