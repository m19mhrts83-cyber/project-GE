# 【候補】617 資金移動係（J専）

寄せ（資金移動）の **定型作業の型**。**（J専）＝Jarvis実行専属**。起動は **人が頼む** が本線。

| 項目 | 内容 |
|---|---|
| 識別 | **（J専）**は旧名の印。実行は Jarvis・Codex（2026-11-19〜。Claude 等は送金しない） |
| 位置づけ | プレイブック枠。通常社員のように他ツール実行しない |
| 合図 | **`/adjust_cash`**＝本係発動（人が頼む言い回しも同義。616 手渡しは副） |
| 実行入口 | Cursor **`/adjust_cash`**（skill `adjust-cash`・Jarvis） |
| 促し | **616**（検知のみ → Jarvis へ手渡し） |
| 設計正本 | [`設計案_20261021.md`](./設計案_20261021.md) |
| Cursor ルール | `.cursor/rules/jarvis-agent-617-fund-transfer.mdc` |
| Slack | `#report`／`#consult` `【報告】617 資金移動（J専）｜…` |
| 組織図 | [ビルダー共有](https://agent-team-builder-teal.vercel.app/s/uksxiDIzE1AEckKH)（追記待ち・表示名に（J専）） |
| 作業フロー | [`flow.md`](./flow.md) · [FF編集](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_duOrNmGET7-E_c7AAQE9fLfO) · [閲覧](https://flowforge-259747770348.asia-northeast1.run.app/share/NYLpUySk0tY27PvI) |
| 指示書 | [`CLAUDE.md`](./CLAUDE.md) |

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/617](https://jarvis-dashboard-amber.vercel.app/agent-team/617)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_duOrNmGET7-E_c7AAQE9fLfO](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_duOrNmGET7-E_c7AAQE9fLfO)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

