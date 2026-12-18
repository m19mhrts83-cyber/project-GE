# 【運用確認】業者開拓フォロー係

- **AIオートメーション（FlowForge）**: [業者開拓 見守り（516／GHA16:00）](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_dCheumorewDolXnfpksSuWKu)（設計図・実行エンジンではない）
- **本線**: `scripts/jarvis_vendor_outreach_stall_runner.py --lane all`
- **UI**: vendors · repair-vendors · mgmt-vendors
- **Grok 関係**: 〔Grok:S2+S4+S9〕— **実行はホーク（S4）／番頭さん（S2・S9）／見守り・補給は 516**（開拓の二重実行はしない）
- **S2 の送り手は番頭さん（VM）だけ**（2026-12-13 松野さん決定）。ホークは S2 を送らず番頭さんへ渡す
- **S9（管理会社）の送り手も番頭さんだけ**（2026-12-18 松野さん決定）。ホークは S9 を送らず番頭さんへ渡す

| 項目 | 内容 |
|---|---|
| ID | 516 |
| 役割 | S2/S4/S9 の見守り（枯渇検知・Drive補給・sync_meta・週次 Slack）。開拓実行はしない |
| 報告 | 週次 #report（healthy）／即時 #ops |
| 状態 | 運用確認（格上げ条件: `docs/promote-to-ops.md`） |

正本指示: [`CLAUDE.md`](./CLAUDE.md)

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/516](https://jarvis-dashboard-amber.vercel.app/agent-team/516)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_dCheumorewDolXnfpksSuWKu](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_dCheumorewDolXnfpksSuWKu)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

