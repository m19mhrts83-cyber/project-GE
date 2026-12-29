# 【運用】残り棚棚卸し係 — 一目でわかる1枚

- **AIオートメーション（FlowForge）**: [flow_Bg6KgS6OkPTWMeQZ1DnJLf59](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_Bg6KgS6OkPTWMeQZ1DnJLf59)

| 項目 | 内容 |
|---|---|
| 役割 | 止まっているタスクと残り棚の棚卸し（報告のみ・Todoist更新なし） |
| 合図 | 毎週土曜朝／頼まれた時（定時はマージ後に登録） |
| 権限の境界 | Todoist GET・週1通 #ops／更新・closeは寿限無・318 |
| 報告 | #ops に件数と閉じ確認候補の題名（最大10件）を週1通 |
| 相談 | Slack `#consult` |
| 指示書 | [CLAUDE.md](./CLAUDE.md) |
| フロー | [flow.md](./flow.md) |

詳細・チェックリストは `CLAUDE.md`。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/812](https://jarvis-dashboard-amber.vercel.app/agent-team/812)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_Bg6KgS6OkPTWMeQZ1DnJLf59](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_Bg6KgS6OkPTWMeQZ1DnJLf59)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->


## 確定（2026-12-29）

Q1=A（報告だけ）・Q2=B（土曜朝）・Q3=B（停滞30日／閉じ確認90日）・Q4=B（#opsに件数と題名10件まで）・Q5=A（Todoist＋残り棚md）。変化なしでも毎週1通は暫定。

実行: `~/selenium_env/venv/bin/python scripts/jarvis_shelf_inventory_812.py run --dry-run`。本番は `--dry-run` を外す。定時案は土曜09:00 JST（未登録）。
