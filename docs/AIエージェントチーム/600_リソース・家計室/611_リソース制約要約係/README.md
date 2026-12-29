# 【運用】リソース制約・配車係（611）

- **AIオートメーション（FlowForge）**: [flow_azD9MyV6Lk3Pn63YMzf9uIFo](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_azD9MyV6Lk3Pn63YMzf9uIFo)

AI使用状況を把握し、レビュー結果を踏まえて社員の **動く頻度を減らす／増やす**提案をする係。

- 詳細: [`CLAUDE.md`](CLAUDE.md)
- フロー: [`flow.md`](flow.md)
- 報告: `#ops`（増減案は `#consult`）
- 813は611へ統合済み

2026-12-29 松野さん決定で運用へ。週1でAIの枠と頻度の案を報告し、週のメモを `sync_meta` の専用キーへ保存する。頻度変更は本人確認後。

- 定時案: **土曜09:00 JST**。Orcaの登録はマージ後に大佐（今回未登録）。
- 運用: `cd ~/git-repos && python3 scripts/jarvis_resource_611.py run`
- 読むだけ: 同じコマンドに `--dry-run`。試運転の `trial` も引き続き使える。
- 出口: 毎週 `#ops`、減・増の案がある週は `#consult`。DB書込は `sync_meta` の `resource_611_weekly_memo` だけ。
- Cursor月の8日以内の控えは参考値。1/6〜1/9の `partial` 見込みは失敗扱いにしない。
- 残り: 定時登録・初回本番確認、8日基準の正式判断、返事の保存・レビュー入口の運用・採用済み判断の自動適用。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/611](https://jarvis-dashboard-amber.vercel.app/agent-team/611)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_azD9MyV6Lk3Pn63YMzf9uIFo](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_azD9MyV6Lk3Pn63YMzf9uIFo)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->
