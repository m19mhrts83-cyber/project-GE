# 【運用】コメント起動係（317）— 一目でわかる1枚

- **AIオートメーション（FlowForge）**: （作成後に URL）

| 項目 | 内容 |
|---|---|
| 役割 | Slack FB／Todoistコメントを常駐で拾い Ack→許可リスト AI→Slack報告 |
| 合図 | launchd 2〜5分／GHA stale／Webhook／手動 |
| 権限の境界 | L1 Ack＝自動可／L2＝許可リスト／外に出す・金＝人 |
| 報告 | 緑は Slack `#ai-hub`、黄・赤は `#report`（5行以内）。`#report` は判断待ち・失敗・Mac停止だけで、受付・メモは出さない |
| 相談 | Slack `#consult` |
| 指示書 | [CLAUDE.md](./CLAUDE.md) |
| 今回の依頼 | [TASK.md](./TASK.md) |
| フロー | [flow.md](./flow.md) |
| 入出力 | `input/` · `output/` · `tests/` · `config/` |
| 設計 | [`44_コメント常駐起動_317_20261022.md`](../../44_コメント常駐起動_317_20261022.md) |

詳細・チェックリストは `CLAUDE.md`。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/317](https://jarvis-dashboard-amber.vercel.app/agent-team/317)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_xSUdJZJb541Dn4FPzRlJ_m22](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_xSUdJZJb541Dn4FPzRlJ_m22)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->
