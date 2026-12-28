# フロー — 朝便返信下書き作成（211）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/211](https://jarvis-dashboard-amber.vercel.app/agent-team/211)と、このフォルダの [`flow.json`](./flow.json)
- FlowForge は移行期間の参考・読むだけ: [flow_gvDWblu8H38otZzGm66S4Znv](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_gvDWblu8H38otZzGm66S4Znv)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

更新: 2026-12-28（Mac/GHA併用・朝便通知は同一JST日に1回）

## 本線（毎朝 07:30 JST・クラウド）

1. 前日までの取込（Gmail／Chatwork→MD は既存 GHA 05:00 等）→ OneDrive `5.やり取り.md`
2. GHA `jarvis-reply-draft-211.yml` 起動
3. Graph で管理会社（101〜104）の `5.やり取り.md` を materialize
4. `night_triage --lane partner`（heuristic）→ 211 フィルタ（lookback21・見積B・社ごと最新1件・テンプレ下書き）
5. Graph PUT で正本保存: `4.送信下書き.txt` / `4.LINE送信下書き.txt`
6. 起案または要確認あり → 共有の日付印を確保できた初回のみ Slack `#ai-hub`。同日2回目も正本保存・実行記録は継続。見積B待ち → `#consult`／失敗 → `#ops` は抑止しない
7. 人が確認。「これで送ってOK」まで送信しない

## 入口

| 役割 | パス |
|---|---|
| GHA 本線 | `scripts/jarvis_gha_reply_draft_211.py` / `.github/workflows/jarvis-reply-draft-211.yml` |
| Mac 保険 | `scripts/jarvis_reply_draft_211.py --morning` / launchd `reply-draft-211` |
| Graph | `scripts/jarvis_onedrive_graph.py`（読取・PUT・子一覧） |

停止: Secret `JARVIS_REPLY_DRAFT_211_GHA_DISABLE=1`  
詳細: `docs/runbook-211.md` / 図: `docs/flow-overview.html` / Graph: `docs/Jarvis_OneDrive_Graph.md`

朝便の共有印は既存 Supabase `sync_meta`。DB変更なし。印の確認不能時は朝便投稿を保留し `#ops`。
投稿前の確保後に停止した場合も印は残す。Slack 到達を確認してから人が復旧する。
dry-run は印を読むだけ。調査・テスト: [`docs/morning-dedup-20261228.md`](docs/morning-dedup-20261228.md)。
