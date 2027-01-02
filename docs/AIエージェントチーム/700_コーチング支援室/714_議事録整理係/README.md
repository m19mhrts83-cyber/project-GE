# 【運用】714 議事録整理係

Genspark／JPR の録音から「Notion に残す価値あり」を提案し、1件ずつ本人の了承を受けてから、内容別の置き場（当たらない時は電話・面談 Inbox）へページ化する係。

| 項目 | 内容 |
|---|---|
| 本線 | `scripts/jarvis_meeting_minutes_curate.py` |
| Hot | Genspark（`jarvis_genspark_meeting_fetch.py`） |
| Warm | Notion。置き場は了承の時に内容別の案から選ぶ（一覧は非公開 `config/meeting_places.private.json`・見本 [`config/meeting_places.example.json`](../../../config/meeting_places.example.json)。当たらない時は `_Inbox`＝[`config/notion_phone_meeting.yaml`](../../../config/notion_phone_meeting.yaml)） |
| 試運転 | [`scripts/jarvis_minutes_714_trial.py`](../../../scripts/jarvis_minutes_714_trial.py)（dry-run。見送りは `skip`／`unskip`） |
| 除外 | 家族会議週次（711／`jarvis-family-meeting-weekly`） |
| 確認 | **無言作成禁止**。整理は頼まれた時だけ → 試運転で番号 → 1件ずつ本人の了承 → `apply --run <run_id> --select N` |
| 組織図 | [ビルダー共有](https://agent-team-builder-teal.vercel.app/s/uksxiDIzE1AEckKH) |
| 作業フロー素案 | [`flow.md`](./flow.md)（FlowForge 未作成） |
| 指示書 | [`CLAUDE.md`](./CLAUDE.md) |
| 停止 | `JARVIS_MEETING_MINUTES_CURATE_DISABLE=1` |
| 試し | 話者の声紋照合 PoC [`docs/話者声紋照合_PoC_20261208.md`](./docs/話者声紋照合_PoC_20261208.md)（未組み込み） |

FlowForge共有（2026-11-22登録）: [flow_q41qaFFwQ_pX4m6qg04oLb3H](https://flowforge-259747770348.asia-northeast1.run.app/share/HI4KOYwORPb7ZG1d)。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/714](https://jarvis-dashboard-amber.vercel.app/agent-team/714)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_q41qaFFwQ_pX4m6qg04oLb3H](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_q41qaFFwQ_pX4m6qg04oLb3H)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->
