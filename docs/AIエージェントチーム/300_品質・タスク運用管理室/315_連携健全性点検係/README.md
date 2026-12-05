# 【運用確認】連携健全性点検係 — 一目でわかる1枚

- **AIオートメーション（FlowForge）**: [flow_S5g_i7CCiE0P6RKIp2_MkMTA](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_S5g_i7CCiE0P6RKIp2_MkMTA)
- **流れ図（HTML）**: [docs/flow-overview.html](./docs/flow-overview.html) ← **Gmail token 監視を含む3系統**

| 項目 | 内容 |
|---|---|
| 役割 | WeStudy/GHA ＋（Mac）オプチャ1回トライ ＋ **Gmail token 切れ／send欠落** |
| きっかけ | **本線: 日曜 21:00 GHA**／**補完: 日曜 21:45 Mac** |
| ゴール報告 | Slack **`#ops`**（未解決・Gmail再同意要は `#consult`。チャット報告なし） |
| 権限の境界 | オプチャ既知復旧1回＝可／QR・Gmail再同意・大量YAML・WeStudy再実行＝人 |
| 実行 | `--cloud --post`（GHA）／`--remediate-once --post`（Mac・Gmail含む） |
| Workflow | `.github/workflows/ops-health-315.yml`（cloudは Gmail スキップ→Mac委譲） |
| 指示書 | [CLAUDE.md](./CLAUDE.md) |
| フロー | [flow.md](./flow.md) |
| 異常時 | [docs/incident-flow.md](./docs/incident-flow.md) |

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/315](https://jarvis-dashboard-amber.vercel.app/agent-team/315)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_S5g_i7CCiE0P6RKIp2_MkMTA](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_S5g_i7CCiE0P6RKIp2_MkMTA)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

