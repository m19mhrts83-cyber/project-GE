# 【運用確認】タスク処置係 — 一目でわかる1枚

- **AIオートメーション（FlowForge）**: [flow_HyQRXkqw8SMz_Jg1ipPsQVcp](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_HyQRXkqw8SMz_Jg1ipPsQVcp)
- **人の依頼**: Cursor `/todoist-batch`（掃除）／入口は `/todoist`／「閉じて N」
- **続き**: [PROGRESS.md](./PROGRESS.md)

| 項目 | 内容 |
|---|---|
| ID | `313` |
| 役割 | 確認のみ close／要判断はオーナー残し。**処置・完了は Todoist コメント必須** |
| 合図 | `/todoist-batch`・Todoist掃除・完了相当・313 digest |
| 権限の境界 | 確認のみ＝自動 close 可／方針・金・対外＝人 |
| 報告 | Slack `#ai-hub` |
| 相談 | Slack `#consult`（金曜「313 週の整理」1通） |
| 指示書 | [CLAUDE.md](./CLAUDE.md) |
| フロー | [flow.md](./flow.md)（微修正はここ） |
| CLI | `scripts/jarvis_todoist_313_weekly.py`（本線・金曜 20:00 週の整理）／旧 `jarvis_todoist_313_digest.py` |
| 状態 | Phase1 実装済・運用A〜B（定時はC） |
| 対になる係 | [312 Todoist起票整理係](../312_Todoist起票整理係/) |

出典: Agent Team Builder「物件と連絡の見守り隊」／更新 2026-10-21

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/313](https://jarvis-dashboard-amber.vercel.app/agent-team/313)。flow.json はまだ（[`flow.md`](./flow.md) の図が今の正）
- FlowForge は移行期間の参考・読むだけ: [flow_HyQRXkqw8SMz_Jg1ipPsQVcp](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_HyQRXkqw8SMz_Jg1ipPsQVcp)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

