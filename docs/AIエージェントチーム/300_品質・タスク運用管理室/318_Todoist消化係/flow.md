# 318 Todoist消化係 — 作業フロー（読み方メモ）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/318](https://jarvis-dashboard-amber.vercel.app/agent-team/318)と、このフォルダの [`flow.json`](./flow.json)
- FlowForge は移行期間の参考・読むだけ: [flow_HMy15MUxWiSpw5QgAPYa_8e4](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_HMy15MUxWiSpw5QgAPYa_8e4)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

正本は FlowForge [flow_HMy15MUxWiSpw5QgAPYa_8e4](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_HMy15MUxWiSpw5QgAPYa_8e4)（承認済み 15 ノード・11 接続）。
ここは「どのノードがどのコードか」の対応表だけ。仕様の文言は FlowForge の各ノードの説明文を見る（ここに写して二重にしない）。

読み方（API）: `.env.jarvis_private` の `FLOWFORGE_READ_PROXY_KEY` を Bearer にして
`https://jarvis-dashboard-amber.vercel.app/api/flowforge/resolve?agentId=318&view=edit` を GET（値は表示しない）。

文字1行: 起動 → [Phase 1] 基準・履歴の読込 → 抽出 → 変化なし除外 → 3分類 → [Phase 2] ①自律実行・停止判定 → #consult 通知 → 本人判断（/313/bulk） → [Phase 3] 判断履歴・【318】コメント整形 → 変更時だけコメント → 日次判定・報告

```mermaid
flowchart LR
  start[起動 毎朝10:30<br/>Phase1は手動] --> L[1-1 基準・履歴の読込]
  L --> F[1-2 対象の抽出]
  F --> U[1-3 変化なし除外]
  U --> C[1-4 3分類]
  C --> X[Phase2 ①自律実行・停止判定]
  X --> N[#consult 通知]
  N --> H[本人判断 /313/bulk]
  H --> R[Phase3 整形・コメント]
  R --> E[日次判定・報告]
```

| FlowForge ノード | 主体 | Phase 1 の実装 | 状態 |
|---|---|---|---|
| start 毎朝の定時実行で起動 | プログラム | `run`（手動）／`run --trigger schedule`（朝枠の担当が 318 の時だけ）。停止スイッチ・朝枠の排他・ロック・313 重なり・接続・本人権限・90分・15件（①の作業着手は60分まで） | 実装（launchd は 2026-11-23 登録済み。移管の記録は `移管手順_10時30分.md`） |
| node_YopbrZa4 採用済み基準・判断履歴の読込 | プログラム | `load_basis`（基準 YAML の adopted／313 `todoist_313_judgments.json`／318 `history.json`） | 実装 |
| node_fetch 対象タスクの抽出 | プログラム | `candidate_filter`＋`rank`（313 overdue の順位付けを直して再利用） | 実装 |
| node_5cc62if9 前回から変化なしの除外 | プログラム | `snapshot`／`detect_change` | 実装 |
| node_classify タスクの3分類判定 | AI（この実行の Claude Code）＋プログラム | `classify`（ルール）→ `--ai-answers`（AI の見直し） | 実装 |
| sub_execute／node_run_a／node_halt_check | AI（この実行の Claude Code）＋プログラム | `jarvis_todoist_318_work`: 2-2 `precheck`（始める前）→ `work/packet.json` → Claude Code が作業 → `import_results`（2-2 取り込む直前・成果物を `work/` へ） | 実装（`--execute-auto` の時だけ。範囲は調査・資料確認・文面下書き） |
| node_znkxTG8H #consult へ通知 | 外部サービス | `handoff.consult_text`→`drafts/`。**件数1行だけ**（2026-12-21 松野さん・答えは DM が主）。送るのは `--send-slack`＋`--publish` の時だけ | 実装（既定は案の保存） |
| （2026-12-09 追加）答え待ちの番号選択 DM | プログラム＋外部サービス（Slack DM）＋人間 | `jarvis_todoist_318_watch_ask`: 読み戻しの直し → 返事の取り込み → 7日で保留 → 古い順に per_day 件・12/23〜1件（DM 前の 313 の A の済みは【完了確認待ち】・閉じない）→ DM。答えは owner_decisions → GHA reflect | 実装（orca_bot: 318 は送る箱 `watch_outbox.json` まで → ラス隊長の Orca 定時が `jarvis_todoist_318_watch_send.py send` で送る → ボタンの答えと、`replies` が読んだスレッドの番号・言葉の返事は watch_ask_picks → 翌朝 318 が取り込み。鍵を替えた時刻 `links_valid_from` より前の答えの無い問いは聞き直す） |
| node_human_review /313/bulk で判断 | 人間 | `sync_meta.todoist_318_bulk_queue` → `jarvis_todoist_cleanup_bulk.py` が画面へ。回答は owner_decisions → `fetch_owner_answers` で読み戻し | 実装（載せるのは `--publish` の時だけ） |
| （③の渡し先）312 今週の9件 | プログラム | `sync_meta.todoist_318_weekly_handoff` → `jarvis_todoist_weekly_pick.py` の候補 | 実装（載せるのは `--publish` の時だけ） |
| node_format_log 判断履歴の整形 | プログラム | 内部ログ（`runs/<run_id>.json`）＋【318】コメントの下書き `comment_draft`（`jarvis_todoist_318_comment.format_comment`） | 実装 |
| node_comment Todoist コメント反映 | 外部サービス | `jarvis_todoist_318_comment.write_comments`（保存後・変化のある件だけ・重複確認・応答不明は照合待ち・317 除外の確認） | 実装（書くのは `--write-comments` の時だけ） |
| end 日次結果判定・報告 | プログラム | success／partial／failed／stopped の判定、`#ai-hub` 報告案の保存（送るのは `--send-slack` の時だけ） | 実装 |

> 2026-12-30: n13 は聞く前（候補を選ぶ時と送る直前）にほかの担当の【質問予定】と質問台帳を確かめ、自分の【質問予定】を書いてから送る。残す・言葉の返事は「【本人回答】」を1行（`scripts/jarvis_todoist_318_ask_once.py`）。工程の数と線は変えない。
>
> 2027-01-03: 答え待ち（n13）は週1回のまとめ。月曜の回だけ、古い順に最大8件を送る箱に1通分置き、ラス隊長の定時が `#consult` に送る。返事はスレッドに「番号-答え」。枠の決まり auto_close: false の間は、本人の済み・やめるも閉じずに【完了確認待ち】を書く（下の「閉じてから」はこれが上書き）。保留は7日。

> 2026-12-29: 「同時3件」の枠の中だけで動く（`scripts/jarvis_todoist_318_slot.py`・`config/todoist_318_slot.yaml`）。抽出・コメント・DM・週次と /313/bulk への掲載・金曜の片付けは枠の中だけ。枠の外の締切・繰り返しは寿限無へ1日1通（`watch_send.py send`）。自動の close はやめて「【完了確認待ち】」コメント、本人の済み・やめるは「【完了】本人回答」を書いてから閉じる。下の表の「先に閉じる」はこれが上書き。

> 2026-12-30: 済み検出の根拠は、タスクの作成日時と最後の他者コメントより後の物だけ。一覧・相談の投稿は除外。確かめて閉じるのは寿限無。

> 2026-12-29（2・アイテム763）: 枠の中は期日・追加日・件数の上限に関係なく毎朝すべて見る（下の表の 1-2 の「候補」と古い物の拾い・15件は、枠の絞り込みを切った時の条件）。作業・問い・コメントは変化が無ければ重ねない。

> 2026-12-21（2）: 松野さんの答えで n13〜n15 を確定、#consult は件数1行、① の材料はラス隊長の Orca 定時（入口 `scripts/jarvis_todoist_318_work.py check`）。
> 2026-12-21: `flow.json` を実物照合版にした（n01〜n12 を実装・実ログで埋め、図に無かった n13 答え待ちDM・n14 済み検出・n15 30日動きなし一覧を仮置き、n16 313 定時分を追加）。未決は `flow.json` の `unconfirmed`。

## やらないこと（いまの範囲）

① のコード修正・テスト・PR 作成（将来）・定期起動の登録・313 の 0.5 の移管・他エージェントへの依頼。① の実行は `--execute-auto` の時だけ。Todoist へのコメントは仕組みとテストまで（`--write-comments` は松野さんの了承後）。
Slack 送信と /313/bulk・週次への掲載は、仕組みとテストまで。実際に載せる・送るのは松野さんの了承後に `--publish`／`--send-slack` を付けて動かす。

未完了一覧 → Todoist の更新／作成とコメントの最終日を比較 → 30日以上なら履歴と大佐向け一覧へ → #ai-hub の報告に新規・継続の内訳。読取枠を超えた件や日時が不明な件は未確認と表示する。

終了判定 → 本実行の `--send-slack` で failed なら #ops。定時 runner は非ゼロ終了時に当該 run の通知済み印を確認して補完する。停止スイッチと313担当の正常スキップは通知対象外。
