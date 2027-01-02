# 【運用】リソース制約・配車係

ID: **611**。〔Grok:Resource〕ミックス。報告先: Slack `#ops`（判断は `#consult`）。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/611](https://jarvis-dashboard-amber.vercel.app/agent-team/611)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_azD9MyV6Lk3Pn63YMzf9uIFo](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_azD9MyV6Lk3Pn63YMzf9uIFo)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_azD9MyV6Lk3Pn63YMzf9uIFo](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_azD9MyV6Lk3Pn63YMzf9uIFo)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図（あれば）: [`flow.md`](./flow.md)

## 1. 役割

- やること:
  - **AI 使用状況**を把握する（Cursor／Claude Code／Codex／GenCode／Grok 等の枠・消費・停滞の兆候）
  - 週次で制約サマリー（何が逼迫／余裕か）を短く出す
  - **レビュー結果（松野／ホークのダメ出し・意図OK）を踏まえ**、各社員の **動く頻度を減らす／増やす**案を出す（リソースコントロール）
  - 案は提案まで。launchd・FlowForge スケジュール・合図の変更は **人確認後**に Jarvis が反映
- やらないこと:
  - kintone 等の未採用ツールを正にしない
  - 無断で社員を止めたり、頻度を本番変更したりしない
  - APIキー・課金カード操作・自動課金アップグレード

## 2. 動き出す合図

- [x] 時間: **週1回・土曜09:00 JST案**（Orca 定時の登録はマージ後に大佐。まだ未登録）
  - `cd ~/git-repos && python3 scripts/jarvis_resource_611.py run`
  - 既存314 runnerの使用量集計・日々の見張りはそのまま。週次フローの運用口は別で、既存集計を再度呼ばない。
- [x] 変化・失敗を見回ったら: 枠逼迫・連続 Fail・「社員が動きすぎ／止まっている」指摘
- [x] 時間: **毎日 08:20・18:20 使用量の見張り**（鮮度監視に相乗り・AI なし。`jarvis_ai_usage_watch.py`。流れは `49_` R13 の 7.）
- 注: Mac 見張り（`/api/mac-watch`）の止まり判定は 15 分・2 回連続で初めて #ops に🔴（2026-11-28 変更。瞬断は通知しない。詳細は 59_）
- [x] 人が頼む: 「リソース見て」「頻度調整して」

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ✅ | 週次材料・レビューコメント |
| CLI | ✅ | 状態 JSON・ログ・`agents_registry` 読取（書込は提案→人確認） |
| 外部連携 | ✅ | 週次の Slack #ops・増減案がある時 #consult、sync_meta の専用キーだけ書込。秘密は env のみ |
| ブラウザ | △ | 利用枠ダッシュボードの目視（値はチャットに貼らない） |

**人が確かめる（必須）**: 頻度の本番変更、ツール有料枠の増減、代行・割り振りの切替（旧813を統合済み）。

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 週次サマリー・使用状況 | Slack `#ops` |
| 頻度の増減案・要判断 | Slack `#consult` |
| 枠切れ時の割り振り案（旧813分） | `#ops` ＋必要なら Todoist `要Jarvis連携` |

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | 大佐に依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

## 5. 成果物の置き場

- `~/.jarvis_state/611/runs/`（週次メモ・送達結果。公開リポの外）
- Supabase `sync_meta` の `resource_611_weekly_memo`（直近の週のメモ。既存キーを上書き）
- 正本メモ: `docs/AIエージェントチーム/15_FlowForge全体系_進捗_20261010.md`（ツール方針）／`agents_registry.yaml`（頻度メモは note 欄提案）
- FlowForge: `flow.md` の URL

## 6. 作業手順

1. 使用状況を集める（枠残り・直近 Fail・社員の起動回数の目安）
2. レビュー結果を見る（意図OK／ダメ出し／「動きすぎ」「足りない」）
3. 制約サマリー 5〜10 行
4. **頻度コントロール表**を付ける（社員ID・現状合図・提案: 減／据置／増・理由1行）
5. `#ops` にサマリー、増減案は `#consult`（または同報で「確認ください」）
6. 了承後だけ Jarvis が registry／launchd／Flow 定義へ反映

### 頻度コントロール表（型）

```
| ID | 係 | 現状 | 提案 | 理由 |
|---|---|---|---|---|
| 114 | 物件一次判定係 | 新着都度 | 減（1日1回まとめ） | レビュー遅延・枠逼迫 |
| 315 | 連携健全性点検係 | 夜間 | 据置 | Failなし |
```

## 6b. 週次の運用（2026-12-29・アイテム520）

松野さんの12/29決定「上げる（週1で枠の表を Slack へ・頻度は案だけ）」で運用へ。試運転3回（12/28 の `611-20261228-193124`・`611-20261228-202329`・`611-20261228-212315`）が続けて ok。PR #1431・#1434・#1550 はマージ済み。

```bash
cd ~/git-repos
python3 scripts/jarvis_resource_611.py run --dry-run  # 読取と手元保存だけ
python3 scripts/jarvis_resource_611.py run            # 運用（定時は大佐がマージ後に登録）
python3 scripts/jarvis_resource_611_trial.py status
```

- `~/git-repos/.env.jarvis_private` の必要なキーだけを読み、値は表示しない。`JARVIS_RESOURCE_611_DISABLE=1` で投稿・DB書込を止める。
- 出口: 毎週 `#ops` に Claude 週・Codex 週・Cursor 月（Gemini 週も併記）の枠と頻度の案の件数。減・増のある週だけ `#consult` に社員ごとの案と理由。全員の表は手元メモ、週の要点は `sync_meta`（key=`resource_611_weekly_memo`）。他の表・キー・DB関数は書き換えない。
- 週は月曜始まり（JST・ISO週）。同じ週の結果を手元の `delivery-<週>.json` に固定し、成功した出口は再実行しない。失敗した出口だけ再試行。送信結果が `unknown`／中断時の `sending` なら自動再送せず、大佐が実投稿と receipt を照合する。配信記録は消して再送しない。
- `ok`／`partial` は投稿・記録対象。入力失敗（`failed`）は投稿・DB書込を止めて exit 1。配信の失敗も exit 1（収集結果と配信結果は分けて残す）。本番投稿の初回確認はマージ・定時登録後。
- Cursor 月の8日以内の控えは参考値（仮置き）。8日超・控えなしは `partial`。1/6〜1/9の請求月切替後は `partial` の見込みで、失敗扱いにしない。参考値で頻度の減・増を決めない。
- **頻度の変更は案まで**。採用・定時・担当の変更は本人確認後。今回も定時登録・本番投稿・DB書込はしていない。
- 残り: 定時登録（大佐）、初回の投稿とDB書込の実確認、Cursor8日基準の正式判断、n05の返事の保存・レビュー入口の運用・採用済み判断の自動適用。これらを未実装のまま自動で有効にしない。
- テスト: `python3 -m unittest scripts/tests/test_resource_611.py scripts/tests/test_resource_611_trial.py`

## 6c. 試運転の経緯（2026-12-26〜28・読むだけ）

週次フロー（[`flow.json`](./flow.json) n01〜n07）を通しで動かす、読むだけの版。集計（週次）・見張り（毎日）・配車案は既存の実装のままで、呼ばない。

```bash
cd ~/git-repos
python3 scripts/jarvis_resource_611_trial.py trial            # ai-usage・社員登記・判断の記録を読む
python3 scripts/jarvis_resource_611_trial.py trial --sample   # 架空の見本
python3 scripts/jarvis_resource_611_trial.py status
```

- 送信・削除・お金・Supabase への書き込み・定時の変更はしない。記録は `~/.jarvis_state/611/`。停止は `JARVIS_RESOURCE_611_DISABLE=1`。
- 頻度の案（n04）は、分からなければ据置。レビュー結果を優先し、レビューの無い社員は「AI を使う・逼迫・毎日以上」の時だけ減（Q2）。
- **仮置き（黄・2026-12-28）**: Cursor 月は直接読めない時、土曜の Chrome 取得の控え（ai-usage と同じ元）が8日以内なら「○日前の記録」の参考値として判定する（status は ok になれる）。8日超・控えなしは partial。参考値は頻度の減・増の根拠にしない（逼迫の値が増を止めるのはそのまま）。請求月が替わった控えは ai-usage が返さないので、次の土曜まで partial。
- 2026-12-26 松野さん決定（`flow.json` の `decisions`）: 70% 注意・90% 逼迫／レビュー優先／レビューと採用済みの判断は `owner_decisions` から読む（読めない時は未確認・全員据置）／週のメモは `sync_meta`（`resource_611_weekly_memo`）／使用状況は毎週 Slack。状態は当時製作中（12/29の決定で運用へ）。
- 試運転は本番の表へ書かず Slack にも送らない。書く予定の行は `runs/<run_id>.sync_meta.json`、文面は `runs/<run_id>.slack.txt`。運用口は§6b。
- レビュー結果の記録: `python3 scripts/jarvis_owner_decision_log.py add --surface agent_review --employee <社員ID> --subject "頻度のレビュー" --scope once --final-text 動きすぎ|足りない|意図OK`。今回だけは7日で切れる（仮置き）。次回も使う時は `--scope standing`。手で試すには `--reviews`（`{"社員ID": "動きすぎ"}`）。
- 型にした社員: 613 Zaim鮮度・二重取込係、615 円動向報告係。
- テスト: `python3 -m unittest scripts/tests/test_resource_611_trial.py`

## 7. 改善ログ

| 日付 | 内容 |
|---|---|
| 2026-12-29 | 松野さん決定で運用へ。週次runの出口をSlackとsync_meta専用キーへ限定し、週ごとの再送防止・出口ごとの再試行を追加。定時案は土曜09:00 JST、登録・初回本番確認は大佐。開発中の実行はdry-runのみ |
| 2026-10-09 | Phase D スタブ |
| 2026-10-10 | 使用状況把握＋レビュー連動の頻度コントロールを役割に追加 |
| 2026-11-01 | 本人契約・使用量を4サービスで一次確認。詳細は `output/20261101_AI使用量管理_本人条件確認.md` とObsidian正本。請求日／月間補充／週次／短期枠を区別し、Genspark Standard無料枠をGenCode用に数えない。課金・起動頻度・代行チェーンは未変更 |
| 2026-11-06 | 実装 第1弾: `scripts/jarvis_ai_usage_weekly.py`（Claude Code・Codex はローカルログ、Cursor・GenCode・ChatGPT は手入力）。314 の土曜 runner に相乗り。Supabase は案のみ（`output/20261106_実装1_使用量集計の結果.md`） |
| 2026-11-09 | Supabase は新テーブルを作らず既存 `metrics`／`sync_meta` に載せる形へ（`--push` は未了承で未使用）。Cursor の自動取得 `scripts/jarvis_cursor_usage_fetch.py` を追加（ログイン済みブラウザ・非公開 API・失敗しても止めない）。Grok Bot 週次％も表に追加 |
| 2026-11-10 | 実装 第2弾（動きB 配車案）: `scripts/jarvis_ai_dispatch_suggest.py`。TASK.md か題から種類を判定し、使用量（その場で集計）で割り振り先・理由・外した候補・次の担当3行の文面を作る。既定は `.jarvis_state/dispatch_suggestions/` に書くだけ。`--post` で #consult（松野さんが文面 OK した後だけ）。LLM なし |
| 2026-11-10 | 実装 第3弾: 配車案への ✅／番号返信で、317 が Codex（codex exec）・ミスレモン（claude -p）・ジャービス（Cloud Agent）を起動しドラフト PR で止める `scripts/jarvis_dispatch_launch.py`。お金・対外送信・本番・削除は起動しない。`JARVIS_DISPATCH_LAUNCH_ENABLE=1` まで dry-run |
| 2026-11-22 | 判断用の画面を追加（松野さん依頼）: Jarvis Dashboard `/ai-usage`（お金 →「AI 使用量」）。`scripts/jarvis_ai_usage_snapshot.py --push` が `ai-usage` と同じ4者の枠を読み、sync_meta `ai_usage_now` に「枠ごとの使用率・回復時刻・値の古さ／週・月ごとの最大値／判断の目安」を写す。起動は既存の runner に相乗り（8:20・18:20 の鮮度監視、12:30 の dashboard push）。LLM なし・新テーブルなし。履歴は `~/.local/state/ai-usage/history.json`。**Claude の値はデスクトップアプリからは自動で入らない**（statusLine は対話型の Claude Code だけ）。古い時は 設定→使用量 の数字を `--set-claude --weekly N --weekly-reset <ISO>` で入れる。目安（Max は Pro の約5倍・週枠20%未満が2週で移行提案）は Miss Lemon の案で、本人の確定基準ではない。方針は「1月まで Max、2月から落ち着かせる」（本人 11/22） |
| 2026-11-22 | `/ai-usage` の月額を「エージェントの道具」と「基盤の維持」に分けた（松野さん指定。分け方は `apps/jarvis-dashboard/lib/aiUsage.ts` の `AGENT_TOOL_IDS`。無い id は基盤）。Claude の値の保存を、毎朝の予定タスク `todoist-daily-313` の手順3.5 に足した（松野さん了承。アプリの使用量を読んで `--set-claude --push`。道具が無い時は何もしない） |
| 2026-11-26 | Claude の使用量の保存が 11/22 22:25 から止まっていた。原因（事実）: `todoist-daily-313` の手順3.5（Claude アプリの get_usage → `jarvis_ai_usage_snapshot.py --set-claude --push`）が、11/23 の 318 への移管で消えた。もう1つの道の statusLine（画面つき Claude Code）は、Orca のチャットと Claude アプリが画面なし（stream-json）で動くので走らない。案B（AI なしで読む口）は見つからず: claude CLI に使用量のコマンドなし、`~/.claude` と Orca に値の保存なし。残りは非公式 API（トークンを扱う）か `claude -p`（AI を呼ぶ）で条件に合わない。対応（松野さん了承「当面A」）: Claude アプリの予定タスク `claude-usage-snapshot`（8:00・18:00）と `claude-usage-snapshot-half`（12:30・23:30）を Miss Lemon が登録。手順は Claude アプリの予定タスクの手順に置く。持ち主は 001 大佐。止める時は2本とも（松野さんから Miss Lemon へ）。初回の確認は 001 が 11/26 8:15 に行う |
| 2026-11-30 | Claude・Codex の値が毎晩「古い」になる件を直した（600室の夜のまとめの🟡）。原因: Claude は予定タスクの保存（8:00・12:30・18:00・23:30、間隔 4.5〜8.5 時間）が「古い」の線（3時間）より空いていて、21:30 のまとめでは必ず古かった（保存自体は毎回成功）。Codex は使った時にできるセッション記録だけが元で、使わない時間は増えない。対応: `ai-usage` と snapshot が公式 CLI の残量を直接読む（`claude -p` に control_request の `get_usage` だけを送る／`codex app-server` の `account/rateLimits/read`。どちらもモデルは呼ばない・トークンは扱わない・実験扱いの口なので失敗時は手元の記録＋理由）。11/26 の「claude CLI に使用量のコマンドなし」は、コマンドではなく control_request の口で読めると分かった。画面の更新は `main-checkout-sync`（30分ごと）に相乗りして約2時間ごと（新しい launchd は増やさない）。予定タスク `claude-usage-snapshot`・`claude-usage-snapshot-half`（AI を使う）は、直接読みが launchd で動くのを確かめたら止められる（持ち主 001・松野さん了承後） |
| 2026-12-02 | 600室の🔴即時通知の見張り（AI を使わない precheck）: `scripts/jarvis_600_red_alert_precheck.py check`。Orca の自動実行が30分ごと（7:00〜22:00）に呼び、exit 0=新しい🔴あり→AI（ラコ）／1=なし／2=見張り自身の失敗。🔴は「定例の失敗（再試行でも直らない）・同じ工程の3回連続停止・お金の記録の誤り（読み戻し・集計除外の未確認）・人の操作が必要（ログイン切れ）」だけで、値が古い・連携遅れ・費目の自動直しの失敗は🟡のまま。知らせ済みの控え `.jarvis_state/red_alert_ledger.json` は Slack の投稿 ref つきの `mark-notified` だけが書き、見張りの最終実行は `red_alert_heartbeat.json`（夜のまとめが確かめる）。テスト `scripts/tests/test_jarvis_600_red_alert_precheck.py` |
| 2026-12-06 | ホーク（Grok Bot）の残量を metrics へ（4者の交代ログの依頼・#ai-hub 12/6）。`jarvis_ai_usage_snapshot.py --push` が Grok Bot アプリの保存（`~/Library/Application Support/Grok Bot/sand-client-persistence` の weekly-usage キャッシュの percentUsed・nextResetMs・readAtMs）を読み、metrics `ai_usage_now_pct`／entity `grok_bot` に1日1行（最新で上書き）を写す。アカウント名は写さない。アプリを48時間開いていない値は写さない。画面は `/agent-handoffs`（交代の今と履歴）。起動は既存の snapshot の相乗り（新しい launchd なし） |
| 2026-12-06 | 使用量の見張りと是正（松野さん「使用量の把握は最重要」）。背景（事実）: `jarvis_cursor_usage_fetch.py` が 11/21 からログイン切れで毎週失敗（state に `last_fetch_error` は残っていた）のに、314 の土曜 runner が出力を `>/dev/null` に捨てていて誰も気付かず、11/21 の Grok 100% が2週間画面に出ていた（12/6 松野さんが再ログインして復旧）。対応: `scripts/jarvis_ai_usage_watch.py`（AI なし）を 08:20・18:20 の鮮度監視 runner に相乗り。(a) 値の古さ (b) 取得の失敗 (c) ペース超過 (d) 方針の線（Codex 残り10%以下・ホーク20%／10%・Cursor 月枠切れ）(e) `/ai-usage` の写しの停止を判定し、#ai-hub に1件1〜2行＋コマンド（1日1回・段階が上がれば再掲・復旧1行）。警告・復旧・対応は owner_decisions（surface=`ai_usage_watch`、decided_by=bot/owner）。土曜は `--weekly --push --post` で件数・原因の多い順・直るまでの時間・繰り返し・直し候補1〜3行（sync_meta `ai_usage_watch_weekly`）。Chrome 取得の出力は `~/Library/Logs/jarvis_ai_usage/cursor_fetch.log` に残す。週次表の Grok は取得が8日より古いと「古い（日付 取得）」と出す。閾値は Miss Lemon の案（本人の確定基準ではない）。テスト `scripts/tests/test_ai_usage_watch.py` |
| 2026-12-06 | ホークの残量の食い違いを直す（12/5 に 611 週次が 100%、アプリは 0%）。原因: Cursor の自動取得が 11/21 から毎週失敗し（runner で黙る）、cursor_usage_watch.json の古い Grok 値が毎週写され日付だけ新しくなっていた。取り先を `scripts/grok_usage.py` にまとめ、アプリのキャッシュを主・Cursor 側は測った時刻が新しい時だけ。611 の表と metrics の payload に測った時刻（observed_at）・期限・古い値の理由を載せ、7日より前・アプリの期限切れ・週のリセット後は「古い値」（判定 stale）。Cursor 取得の失敗は 611 の表の下と 314 週次の要確認に1行。fetch は Grok の値を取れた時に `grok_bot_fetched_at` を書く。再ログイン（`--login`）は松野さんの手作業 |
| 2026-12-19 | 夜のまとめの『古い』判定を直す（続く赤の決まり・600室の持ち分）。AI使用量は `ai-usage` の値の新しさで判定し、週次ファイルは更新日が8日を超えた時だけ古い（周期の内は正常）。判定のずれは赤にせず見張りの持ち主が基準を直す。詳細 `../600_夜まとめ_続く赤の決まり_20261219.md` |
| 2026-12-21 | 余り枠⑤（Claude Code 2.1.332→2.1.353 の変更点の還元）で `jarvis_dispatch_launch.py` の `claude -p` 起動引数を直した。原因（事実）: 既定の許可一覧を空白で割っていたため `Bash(gh pr create:*)` が3つに割れて効いていなかった（2.1.332・2.1.353 とも警告だけ出て起動はする）。また 2.1.340 から acceptEdits でも `mv` は確認待ち＝`-p` では拒否になる（2.1.332 は通り、2.1.353 は拒否を隔離環境で確認）。対応: `shlex.split` で1値のまま渡し、`Bash(mv:*)` を足して従来どおりにした。`JARVIS_DISPATCH_CLAUDE_ARGS` で上書きする時も一覧は引用符で1値にする |
| 2026-12-26 | ホークの週枠が 12/23 18:20 から「4日9時間前・cursor.com・100%」の古い値のまま出続けた件（アイテム440）。原因（事実）: Grok Bot アプリが 12/23 17:39 に 1.15.0 へ更新され、週枠の記録が `*.kblob`（1行目が鍵・2行目から JSON）に移った。`grok_usage.read_app_cache` は `*.blob` しか見ず、見張りは読めないことを `except: pass` で黙っていた。残った cursor.com の 12/19 09:00 の値（前の週・回復 12/19 11:17）が「最新」に選ばれていた。対応: ① `*.blob` と `*.kblob` の両方を読む（新しい方）② 回復時刻を過ぎた読み（前の週の値）は最新に選ばない。前の週の値しか無い時は、回復から48時間まで黙り、その後「今週の読みが無い」と出す ③ アプリの記録が読めない時は `fetch:grok`「Grok Bot アプリの週枠が読めない（理由）」を出す。同じ読み方の snapshot・weekly・precheck も一緒に直る。テスト `test_grok_usage.py`（KblobTests）・`test_ai_usage_watch.py`（GrokWeekAndProblemTests） |
| 2026-12-26 | 余り枠③の試運転版を追加（§6b）。`flow.json` を実物と照合して n01〜n09 に埋め直し（n08 見張り・n09 配車案を追加、人の確認 n05 は Slack の文面 n07 の後へ）。問い Q1〜Q6。定時・registry は変えていない |
| 2026-12-26 | Q1〜Q6 の回答を反映（§6b）。判断の記録を読む・sync_meta の予定行と Slack 文面を手元に出す。状態は候補→製作中 |
| 2026-12-27 | ホークの自動の振り替えから S2・S9 を外した（アイテム666）。原因（事実）: 12/12 に作った振り替えの定義が「残り20%で S2・S9 を番頭へ・回復でホークへ戻す」のままで、12/13（S2）・12/18（S9）の番頭さん固定が 611 側に反映されていなかった。12/26 18:20 の回復の知らせが「S2・S9 はホークが引き取り直す」と出た。対応: 振り替えるのは S1 だけ（ペース超過か残り20% → Orca・残り10% → 不在・回復で戻す）。通知文から S2・S9 を消し、`/agent-handoffs` の今日の当番もホークの在・不在によらず S2・S9＝番頭にした。保存済みの状態は直さなくてよい（段階名 `remain20` は読み飛ばす） |
| 2026-12-28 | KPI「AI 使用量」の黄（読めない1枠）を調べた（アイテム589）。事実: 読めないのは Cursor の月枠。12/27 18:19 までは読め、21:30 には「キーチェーンにログインなし」（`cursor-agent status` も Not logged in）。数え方の誤りではない。戻すには松野さんが Mac で `cursor-agent login`。直した所: ① 直接読めない時は、土曜の Chrome 取得の最後の値（`cursor_usage_watch.json` の `total_pct_used`）に戻し、測った時刻と理由を付ける。請求月が替わった後の値は使わない。3時間より古ければ「古い」のままなので、カードは緑にならず、見張りの再ログインの知らせも出る ② KPI カードの説明に、読めない・古い枠の名前と理由を出す |
| 2026-12-28 | 試運転 3・4回目の partial（Cursor 月が不明）を直す（アイテム520）。控えが8日以内なら参考値として読めた扱い（§6b・8日は仮置き） |
| 2026-12-30 | Cursor の月枠が「古い」のまま割り振りに使えない件（アイテム808）。事実: `cursor-agent` のログインが 12/27 18:19〜21:30 の間にキーチェーンから消えた（`Not logged in`）。消えた理由は未確認。Cursor アプリの手元の認証は暗号化されているので使わない。直した所（`scripts/ai_usage_cli.py`）: ① 直接読めず控えが60分より古い時は、既存の Chrome 取得（画面なし・約5秒）をその場で動かして控えを取り直す。同時に1つだけ・失敗後30分は待つ ② cursor 行に直し方のコマンドを出す（`cursor-agent login`、Chrome 側も切れていれば `jarvis_cursor_usage_fetch.py --login`）。直接読む経路を戻すには `cursor-agent login` と本人の承認が要る |

## 人に渡す時に変える所

書き方の手本: [`docs/人に渡せる作り_書き方の手本_20261212.md`](../../../人に渡せる作り_書き方の手本_20261212.md)。値はここに書かない（本物は `.env.jarvis_private`。変数の名前は [`config/personal.example.env`](../../../../config/personal.example.env)）。

- 変数 `OWNER_NAME` … 画面・記録に出す呼び名（「さん」は自動で付く。未設定なら「オーナー」）
- 変数 `SLACK_AI_USAGE_MENTION_USER_IDS` … 警告で呼ぶ人の Slack メンション（`<@U…>` を空白区切り。未設定ならメンションなし）
- 変数 `JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY` … 記録先（相手の Supabase）。値は Secret
- 変数 `JARVIS_CURSOR_USAGE_STATE` … Cursor の使用量の控えの置き場（任意）
- 見る相手 … Claude・Codex・Cursor・Antigravity のうち相手が契約している物だけ。契約が違えば `scripts/jarvis_ai_usage_watch.py` の対象一覧と目安を相手に合わせる
- Slack の出口 … 相手のワークスペースの Webhook（値は Secret）
- 未確認: 相手が契約するエージェントが違う場合の目安の決め方

## 入れる物の一覧

- Python 3.11 と `supabase`（`pip install supabase`）
- 読む先: 各エージェントの手元の状態（Claude・Codex・Cursor・Antigravity の使用量が出る画面・ファイル）。入れ方は各アプリ側
- `~/.local/bin/ai-usage`（`scripts/ai_usage_cli.py` へのリンク。枠を一覧で見る）
- Slack の Webhook（報告先）
- 任意: Orca（振り分け側）・Grok Bot アプリ（ホークの残量の知らせ）
