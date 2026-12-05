# 【運用確認】パートナー連絡整理係 — 一目でわかる1枚

- **AIオートメーション（FlowForge）**: [flow_AZNxdNkT5-DNZyL5pK4AMrbj](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_AZNxdNkT5-DNZyL5pK4AMrbj)

| 項目 | 内容 |
|---|---|
| ID | `111` |
| 役割 | パートナー連絡の取込・差分レポート（送信はしない） |
| 合図 | **本線**: 昼11:50 GHA／夜20:30以降 Mac起動。**副**: 「パートナー確認して」 |
| 権限の境界 | 読む＝自動可／外に出す・消す・金＝人 |
| 報告 | Slack `#report`（更新時のみ） |
| 相談 | Slack `#consult` |
| 人が見る入口 | MD正本＋Slack受動＋Gmail能動（[`運用メモ_人が見る場所.md`](./運用メモ_人が見る場所.md)） |
| やり取り正本 | OneDrive `26_パートナー社への相談/*/5.やり取り.md`（Notionワークログ不要） |
| 26 へのリンク | [links.md](./links.md) |
| Slack 控え | [reports/](./reports/) |
| 指示書 | [CLAUDE.md](./CLAUDE.md) · [エージェント指示.md](./エージェント指示.md) |
| フロー | [flow.md](./flow.md) |
| FlowForge | https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_AZNxdNkT5-DNZyL5pK4AMrbj |
| 状態 | **運用確認中**（定時実装済・昼GHA／夜launchd＋ダッシュボード／更新時のみ `#report`） |

更新: 2026-10-11

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/111](https://jarvis-dashboard-amber.vercel.app/agent-team/111)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_AZNxdNkT5-DNZyL5pK4AMrbj](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_AZNxdNkT5-DNZyL5pK4AMrbj)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

