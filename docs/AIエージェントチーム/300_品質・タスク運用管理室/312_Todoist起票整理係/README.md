# 【運用確認】Todoist起票整理係 — 一目でわかる1枚

- **AIオートメーション（FlowForge）**: [flow_k3luzQfsGTzYu7-2q5fibdXd](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_k3luzQfsGTzYu7-2q5fibdXd)
- **人の依頼**: Cursor `/todoist`・「起票整理して」「認定して」
- **フロー正本**: [flow.md](./flow.md)

| 項目 | 内容 |
|---|---|
| ID | `312` |
| 役割 | **Todoist起票本線**。登録動線①L2採用create／②L0直／③116追加。塩梅 L0/L1/L2 |
| 合図 | 材料できたとき即／人依頼／定期保険／ホーク・JarvisBox |
| 権限の境界 | L0＝操作なし／L1＝見るだけ／L2＝採用・見送り。create は了承後。完了疑いは列挙のみ。close は 313＋オーナー確認二段 |
| 報告 | 即時 L1/L2 とも Slack `#consult`／`#report`（短く） |
| 指示書 | [CLAUDE.md](./CLAUDE.md) |
| 状態 | 設計中（flow 本線化済・Slack L1/L2 カード実装は後続） |
| 対になる係 | [313 タスク処置係](../313_完了候補確認係/)／[116 メール](../../100_連絡・物件動向把握室/116_メール要対応係/) |

出典: Agent Team Builder「物件と連絡の見守り隊」／更新 2026-10-21

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/312](https://jarvis-dashboard-amber.vercel.app/agent-team/312)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_k3luzQfsGTzYu7-2q5fibdXd](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_k3luzQfsGTzYu7-2q5fibdXd)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

