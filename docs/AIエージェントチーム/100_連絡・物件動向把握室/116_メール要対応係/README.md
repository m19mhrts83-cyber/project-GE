# 【設計中】メール要対応係 — 一目でわかる1枚

- **AIオートメーション（FlowForge）**: 未作成（[`flow.md`](./flow.md) が正）
- **組織図**: [ビルダー共有](https://agent-team-builder-teal.vercel.app/s/uksxiDIzE1AEckKH)

| 項目 | 内容 |
|---|---|
| 役割 | 要返信メールを `#consult` で返信／見送り／Todoist。スター付きメールの起票（工程03・Claude予定タスク）も担当 |
| 合図 | 朝・昼GHA・night後・人依頼・健全性（T1〜T5） |
| 権限の境界 | 投稿＝自動可／送信・見送り・起票＝人のボタン |
| 報告 | Slack `#consult`（障害は `#ops`） |
| 指示書 | [CLAUDE.md](./CLAUDE.md) |
| 今回の依頼 | [TASK.md](./TASK.md)（B・C 実装待ち） |
| フロー | [flow.md](./flow.md)（v2・20工程・2026-11-15） |
| 正本 | `docs/Jarvis_メール要対応_Slack操作_20261019.md` |
| 境界 | VR＝516／パートナー報告＝111／下書き定型＝211 |

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/116](https://jarvis-dashboard-amber.vercel.app/agent-team/116)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

