# 【運用確認】業務品質監査係 — 一目でわかる1枚

- **AIオートメーション（FlowForge）**: [flow_33PanU2Pe9a6Wm2upTvxTQ_4](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_33PanU2Pe9a6Wm2upTvxTQ_4)

| 項目 | 内容 |
|---|---|
| ID | `314` |
| 役割 | 今週作った仕組みを週1でレビューし、直して PR |
| 担当 | Miss Lemon（Claude Code）＋機械チェック（launchd） |
| 合図 | 土曜 9:00 機械チェック → 9:30 レビュー |
| 権限の境界 | 読む・直す・PR＝自動可／マージ・外に出す・消す・金＝人 |
| 報告 | Slack `#ops`（要確認あり）／`#ai-hub`（なし。稼働に🔴は `#report`）＋PR |
| 指示書 | [CLAUDE.md](./CLAUDE.md) |
| フロー | [flow.md](./flow.md) |
| 成果物 | `output/YYYYMMDD_週次レビュー.md` |

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/314](https://jarvis-dashboard-amber.vercel.app/agent-team/314)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_33PanU2Pe9a6Wm2upTvxTQ_4](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_33PanU2Pe9a6Wm2upTvxTQ_4)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

