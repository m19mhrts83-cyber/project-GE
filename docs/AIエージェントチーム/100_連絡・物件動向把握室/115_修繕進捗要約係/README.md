# 【運用】修繕進捗要約係 — 一目でわかる1枚

- **AIオートメーション（FlowForge）**: [flow_8Oz3uZqP3nmvAm9-3S4MjiaR](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_8Oz3uZqP3nmvAm9-3S4MjiaR)

| 項目 | 内容 |
|---|---|
| ID | `115` |
| 役割 | パートナーとのやり取りから修繕の連絡を読み、相手ごとの進み具合と返信待ちを知らせる |
| 合図 | 毎日10:30（Mac の launchd） |
| 権限の境界 | 読む＝自動可／外に出す・消す・金＝人 |
| 報告 | Slack `#report`（毎日） |
| 相談 | Slack `#consult`（返信待ちがある日だけ） |
| 指示書 | [CLAUDE.md](./CLAUDE.md) |
| フロー | [flow.md](./flow.md) |
| 状態 | 運用（2026-12-25〜） |

出典: Agent Team Builder「物件と連絡の見守り隊」／更新 2026-12-25

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/115](https://jarvis-dashboard-amber.vercel.app/agent-team/115)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_8Oz3uZqP3nmvAm9-3S4MjiaR](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_8Oz3uZqP3nmvAm9-3S4MjiaR)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->
