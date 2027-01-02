# コメント起動係（317）

Slack FB スレ返信と Todoist タスクコメントを **チャット依頼なし**で拾い、Ack／分類し、許可リスト内だけ AI 処置して Slack に「やりました」と報告する。

設計正本: [`../../44_コメント常駐起動_317_20261022.md`](../../44_コメント常駐起動_317_20261022.md)  
作業フロー: [`flow.md`](./flow.md)

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/317](https://jarvis-dashboard-amber.vercel.app/agent-team/317)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_xSUdJZJb541Dn4FPzRlJ_m22](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_xSUdJZJb541Dn4FPzRlJ_m22)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_xSUdJZJb541Dn4FPzRlJ_m22
- **FlowForge（閲覧 share）**: https://flowforge-259747770348.asia-northeast1.run.app/share/qbbUffZBcoAq1lKG
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図: [`flow.md`](./flow.md)
- CLI: `scripts/jarvis_comment_dispatch.py`
- 部品: `jarvis_todoist_webhook_handle.py`／`jarvis_todoist_event_lifecycle.py`（58_ 段階2の status）／`jarvis_todoist_event_reconcile.py`（58_ 段階3の日1回の補完照合・設定 `config/todoist_event_reconcile.yaml`）／`jarvis_todoist_event_hawk.py`（58_ 段階4 担当未定・要判断だけ「要ホーク」・設定は同じファイルの `hawk:`）／`jarvis_slack_report_fb_poll.py`
- 枠: [`813_代行指揮枠切替係`](../../800_俯瞰UI・投影更新室/813_代行指揮枠切替係/CLAUDE.md)

## 1. 役割

- **やること**
  - L0: Todoist Webhook 受信済みイベントを読む（受信自体は Vercel）
  - L1: 未処理コメント／FB を拾い Ack・分類（Mac 本線／stale 時 GHA 冗長）
  - L1 可視性: Slack は返信＋👀／Todoist は `【Jarvis】見たよ（受けた）`（`40_` 同コンセプト）
  - L2: 許可リスト内だけ Local Agent（Mac）。枠ありなら Cloud フォールバック
  - L2 完了を Slack `#ai-hub`「対応したよ」＋Todoist 同文。冗長時は `(failover)` を付ける
- **やらないこと**
  - 対外送信・振込・解約・無確認 apply
  - 815 返信提案
  - 秘密・トークンの再掲
  - GAS ポーリング
  - 許可リスト外の全コメント自動実装

## 2. 動き出す合図

- [x] 時間: Mac launchd 300秒／GHA 5分（stale 時のみ L1）。JST 0–6時除外
- [x] イベント: Todoist `note:added`（Webhook）／Slack FB スレ返信
- [x] 人が頼む: 「コメント拾って」「317回して」
- [ ] 変化・失敗: heartbeat 長期途絶 → 315／`#ops` 相乗り可

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | 分類・要約 |
| 外部連携（API/MCP） | ○ | Slack／Todoist／Supabase |
| CLI | ○ | `jarvis_comment_dispatch.py` 本線 |
| ブラウザ | △ | 画面照合のみ |
| 画面操作 | × | 対外・課金は人 |

**人が確かめる**: 対外・金・方針・許可リスト外の実装。L1 Ack は自動可。

### 冗長の3層

| 層 | Mac ダウン時 |
|---|---|
| L0 受信 | Vercel Webhook 継続 |
| L1 Ack／分類 | GHA failover（AIなし） |
| L2 AI処置 | Cloud 枠ありのみ／なしはキュー残留 |

停止: `JARVIS_COMMENT_DISPATCH_DISABLE=1`／`JARVIS_COMMENT_DISPATCH_FAILOVER=0`  
夜間除外（JST）: 既定 **0:00〜6:00** スキップ（`QUIET_START`／`END`／`QUIET_DISABLE=1`）

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 完了・対応したよ（緑） | Slack `#ai-hub` |
| 判断待ちのコメント・Phase B の失敗・Mac停止（黄・赤） | Slack `#report`（5行以内・2026-12-11） |
| 受付・メモ・確認のみ・実装依頼 | Slack に出さない。ログと Todoist の受領コメントに残す（2027-01-02） |
| 要判断 | Slack `#consult` |
| 障害・heartbeat 途絶 | Slack `#ops` |

書き出し: `【報告】317 コメント起動｜…`  
**同一未処理メモ集合は再掲しない**（fingerprint／`sync_meta.comment_dispatch_slack_fp`）。連投掃除は `jarvis_comment_dispatch_slack_cleanup.py`。

- 判定色は呼び出し側で明示する（`report_signal`）: 判断待ち・failover（Mac停止→GHA）= yellow／Phase B 失敗・Cloud枠なし・下流 rc≠0 = red／完了だけ = green。report は推定だと常に🟢になるため（2026-11-24）

## 5. 成果物の置き場

- 依頼: [`TASK.md`](./TASK.md)
- **Slack FB の毎日の対応記録**: `output/YYYYMMDD-HHMM_FB対応.md`（Claude 定期タスク `slack-fb-daily` が PR で追加。Drive へ同期。他エージェントはここで経過を見る）
- state: `~/git-repos/.jarvis_state/comment_dispatch.json`
- Slack FB state: `~/git-repos/.jarvis_state/slack_report_fb.json`（`done_at` が付けば対応済み）
- heartbeat: Supabase `sync_meta` キー `comment_dispatch_heartbeat_at`
- Slack dedupe: `sync_meta.comment_dispatch_slack_fp`
- 外部正本: Todoist コメント／Slack スレ

## 6. 作業手順

1. `jarvis_comment_dispatch.py --apply`（Mac）または failover
2. L1 で Ack／分類。確認のみは 313 候補化可（二段維持）
3. Phase B・許可リスト命中時のみ L2
4. Slack は **内容が変わったときだけ** 完了1通。Todoist には `【AIチーム】` コメント
5. Slack FB スレの「受けた → 対応した」は9:00・23:00 起動の `slack-fb-daily` と13:30の同手順（Miss Lemon）。同タスクは当日 `#consult` ルートの「要ボス」＋Jarvis依頼も確認し、判断用Todoistが無ければ重複確認後に起票する（対外送信はしない）。手順は [`40_`](../../40_Slack報告FB_スレ拾い_20261020.md) Phase 2


### FB対応PR

**317 が作るとき**

1. `config/private_paths.txt` と [共通ルール62](../../62_ボット共通ルール入口_20261123.md)（3「公開リポ」・11の共有先別の扱い）を確認する。output・コミットする記録・コミットメッセージ・PRの件名と本文には、取引先名・物件名・部屋番号・住所・金額・入居者等の個人情報を含めない。作成時から「対象物件」「取引先」等に置き換え、元コメントを引用しない。
2. 既存の `claude/fb-daily-…` ブランチで、本文の**先頭行**に `マージ区分: 記録のみ`、`マージ区分: 軽い直し`、`マージ区分: 要判断` のいずれかを書く。記録追加だけは「記録のみ」、小さな文書・ログ・コード修正は「軽い直し」。下記の判断対象を含む場合や迷う場合は「要判断」を選ぶ。
3. 公開用の本文をリポ外の一時ファイルに用意する。**各コミット前**にステージした差分、ファイル名、コミット文、PRの件名・本文を目視し、`python3 scripts/fb_pr_guard.py --body-file "$PR_BODY"` を実行する（`PR_BODY` はそのファイルのパス）。固有名詞や単位のない番号は目視で拾う。該当したら伏せ、ステージし直して再検査する。push前に全コミットを見直す。途中コミットに残った場合は、その履歴を公開せず、最新mainから伏せた変更だけで作り直す。
4. 検査済みの同じ本文でPRを開く（`gh pr create --body-file "$PR_BODY"`）。317はマージしない。

**300 ラス隊長が確認するとき**

毎晩21:10の既存の「300室 本日のまとめ」で、前日以前を含む未マージの317 FB対応PRを見る。ブランチ名や本文の区分だけで決めず、作成元・担当・差分と各コミット・PR本文を確認する。**317作成で300室の持ち物、記録のみか軽い直し、最新コミットのチェックがすべて緑、衝突なし、公開禁止情報なし**をすべて確認できたものだけ、確認したHEADを指定してマージする（`gh pr merge … --match-head-commit <確認したSHA>`）。

条件未達・区分なし・要判断・確認不能、方針／お金／外部送信／新しい自動実行に関わるもの、他室や他ボットの持ち物はマージを保留し、松野さんへPR番号と判断理由を上げる。途中履歴に公開禁止情報があった場合も値は再掲せず、対応判断を上げる。

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-10-22 | 新設。Mac本線＋GHA L1冗長＋Cloud L2フォールバック設計 |
| 2026-10-22 | 対応可視性（L1 見たよ／👀・L2 対応したよ）を 40_ と揃える |
| 2026-10-23 | #report 同一 fingerprint 連投防止。webhook 返信1件失敗でバッチ中断しない。滞留 `note:added` 消化＋cleanup CLI |
| 2026-10-25 | 名乗りを `【AIチーム】` に。FB の「ラベルを付けて再送」依頼と投稿末尾の FB 案内をやめる。毎日の FB 対応（`slack-fb-daily`・`--pending`／`--done`）を追加。記録は `output/YYYYMMDD_FB対応.md` |
| 2026-10-30 | `#consult` ルートの要ボス／Jarvis依頼がTodoistに落ちない穴を確認。`slack-fb-daily` の当日スキャンと重複確認付き判断用起票を追加 |
| 2026-11-23 | AI 社員の記録コメントの除外: 本文が `【318】` で始まるコメントは、本人トークンで書かれて投稿者 uid では見分けられないため、受領を返さず処理済みにする（`jarvis_todoist_webhook_handle.is_agent_comment`。dispatch の報告・Phase B 起動にも数えない）。318 の Phase 3（Todoist コメント）の前提。足すときは `AGENT_COMMENT_PREFIXES` に足す |
| 2026-11-25 | 58_ 段階2: 境界時刻（`sync_meta.todoist_event_lifecycle_since`）より後の Todoist イベントは `status` を回す（claimed→done／同じ event_id は skipped／3回失敗で failed＋`#ops` 1通）。部品 `jarvis_todoist_event_lifecycle.py`。境界より前は processed_at だけ（従来どおり）。止める: `JARVIS_TODOIST_EVENT_LIFECYCLE_DISABLE=1` |
| 2026-12-12 | 58_ 段階3: Mac の回に日1回（前回から20時間あけ）Todoist 活動ログと照合し、Webhook に無い `note:added`・`item:completed` だけを行として足す（`delivery_id=reconcile:<活動ログID>`）。足した行は段階2の流れでそのまま処理。読取失敗は照合範囲を進めず `#ops` 1通。止める: `JARVIS_TODOIST_EVENT_RECONCILE_DISABLE=1` |
| 2026-12-12 | 58_ 段階4: `--reply` で返信して done にした人コメントのうち、317 の分類で要判断（締めの言葉は除く）かつ担当なし（担当者・題名の【NNN】・ラベル 要Jarvis連携／要ボス／要ホーク のどれも無い）のタスクに Todoist ラベル「要ホーク」を足す（同じタスクは一度だけ・`routed_to`／`routed_at`）。止める: `JARVIS_TODOIST_EVENT_HAWK_DISABLE=1`。migration `20261212_todoist_webhook_events_routed_cols.sql` の適用までは「読めない＝回さない」で止まる |
| 2026-12-12 | 58_ 段階4の止まりの数え方: `jarvis_todoist_event_hawk.py stale` で「要ホーク」を付けて48時間ホークの返事が無いタスクを数える（読むだけ）。大佐の昼の定時が読む。本番 migration `20261212_…routed_cols` は同日適用、初回 0件 |

| 2027-01-02 | #report への受付・メモ投稿をやめた（アイテム891）。投稿の大半は自分の受領返信が Webhook で戻り未処理に数えられた分だった。戻す: `JARVIS_COMMENT_DISPATCH_REPORT_ALL=1` |
| 2027-01-02 | 締めの語を含む問いがメモ扱いで #report から落ちる穴を直した（問いの形があれば判断待ち） |
| 2026-11-25 | 報告を判断に集中できる形へ: 先頭が【300 ラス隊長 …】【3xx …】【Jarvis】など AI 署名ヘッダのコメントも `is_agent_comment` で除外（人コメントとして数えない）。報告の各件は「タイトル＋決めること1行」（見出し【…】・「判定:」を剥がし問いの文を優先）、同じ決めること＋同種別は「同じ内容の判断 N件 → 項目でまとめて」に畳む |

## 4. #report の形（2026-10-25 iPhone 見直し・2026-11-25 畳み込み）

2027-01-02〜（アイテム891）: 通知は判断・答え・対応だけにする。#report に出すのは、分類が「判断待ち」の人コメント、Phase B の失敗、Mac停止（failover）だけ（`jarvis_comment_dispatch.slack_targets`）。受付・メモ・確認のみ・実装依頼・317 自身の受領返信（`【AIチーム】`・AI アカウントの投稿）は出さない。全件はログ（`launchd.out.log`）に出し、タスク側には受領コメントが残る。締めの言葉（了承・完了 等）を含んでいても、問いの形（？、〜ますか、〜でしょうか、どちら、A/B・番号などの選択肢）があれば判断待ちとして残す（取りこぼさない方を優先）。元に戻す: `JARVIS_COMMENT_DISPATCH_REPORT_ALL=1`（Mac は `.env.jarvis_private`、GHA は repository variable）。

2026-12-11〜: #report に出すのは黄・赤だけで、`short_report` が「判定:」行込み5行（見出し＋項目2件まで＋次の一手）に縮める。緑は #ai-hub。下の全文の形はログと #ai-hub 向け。

- 先頭1行: `【報告】317 コメント起動｜未処理 N件`（rc・path は出さない。path は failover 時のみ「（Mac停止中・GHA）」）
- 📌要ボス N件 → 項目（番号＋タイトル／種別｜コメント）を空行で区切る（最大5件、超過は「他N件はTodoistで確認」）
- 各件の2行目は「種別｜決めること1行」。コメント冒頭の【…】見出し・定型語は出さず、問い・選択肢の文を優先。同文が複数件なら1項目に畳む（`N. タイトル ほかM件` ／ `同じ内容の判断 N件 → 項目でまとめて`）
- 「次: 判断待ちは大佐に一声」（報告の固定文。窓口は大佐・不在時は番頭さん＝[`78_`](../../78_受け渡し体制_20261222.md)）は判断待ち（要判断・確認のみ）が1件以上の時だけ
- 締めの語だけのコメント（了承です・完了しました 等）は種別「メモ」。問いの形があれば「判断待ち」（`_report_kind`・2027-01-02）
- 対応したよ（Local／Cloud）も同じ形の短報
- 正本の表示ルール: `41_Slackスマホレイアウト_草案_20261022.md`


## 8. アイテム520：読むだけの試運転（2026-12-21）

既に本番用のdispatch・launchd 300秒・GHA stale冗長・Webhook lifecycle/reconcile/hawk・Slack FB巡回とslack-fb-daily・611の起動部品がある。**今回それらを再作成・起動・定時変更しない**。実装が存在することと、本番稼働・成功を確認したことは区別する。

`python3 scripts/jarvis_comment_trial_317.py trial`。既存envが必要。見本は `trial --sample`、直近は `status`。`--apply` はない。試運転は既存dispatchのmainを呼ばず、GET接続・分類・署名除外・Slack未対応判定だけ再利用する。実行時AIなし。

- n01〜n04を読取・分類だけ実行。停止スイッチ `JARVIS_COMMENT_DISPATCH_DISABLE=1` は読取・保存前に止まる。手動試運転は夜間でも読む（既存定時の夜間除外は変更しない）。
- Todoist未処理コメント最大100件。上限到達はpartial（全件取得とは言わない）。Slackは既存の受領済みローカルキャッシュだけで、新着・鮮度は未検証。
- n05本人判断・n06 AI処置・n08相談・n07本番状態更新・n09投稿は未実行。Ack・ラベル・処理済・heartbeat・本番state・Slack・Todoistへの書込は0。611も呼ばない。
- 件数・分類名・成否だけを `~/git-repos/.jarvis_state/317/runs/` と `latest.json` に保存。見本はlatestを上書きしない。取得失敗を0件扱いせずfailed、一部読取不可・上限到達はpartial。CLIはいずれも非0。本文・名前・ID・金額・例外文は保存しない。
- 許可リスト候補数は既存の部分一致判定の観測であり、安全性や実行許可の判定ではない。AI署名も既存 `is_agent_comment` の範囲だけを除外する。
- 2026-12-22 U1〜U4（4〜7番）は松野さんが全部Aで確定（flow.json D1〜D4）: 自動は分類・受領まで／Slackは既存の受領済みキャッシュだけ／本番の記録は既存stateが正／判断は既存の判断ログへ接続（理由は推測せず、読めない時は保留）。判断ログへの接続は未実装（U5）で、接続までは採用済み基準を自動採用しない。状態は運用。定時・launchd・GHAは既存のまま変更なし。工程番号・元の接続は維持。

検証: `~/selenium_env/venv/bin/python -m unittest scripts/tests/test_comment_trial_317.py scripts/tests/test_comment_dispatch_slack_dedupe.py scripts/tests/test_comment_dispatch_runner.py`。試運転証拠とPRはTASK.md。

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private` か GHA Secret。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。

- 変数 `JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY` … 相手の Supabase
- Slack の出口 … 相手のワークスペースの Bot と Webhook（`#ai-hub`・`#report`・`#consult`・`#ops`）
- コメントの名乗り（`【Jarvis】`）… 相手の AI の呼び名に直す
- AI に任せてよい範囲（許可リスト）… 相手の決まりで決め直す。広げる前に試運転 `scripts/jarvis_comment_trial_317.py` で確かめる
- 夜に動かさない時間 … 変数 `JARVIS_COMMENT_DISPATCH_QUIET_START`・`JARVIS_COMMENT_DISPATCH_QUIET_END`（既定 0〜6時）
- Python の場所 … 変数 `COMMENT_DISPATCH_PYTHON`（無ければ `JARVIS_PYTHON`）
- launchd のラベル名 … install スクリプトと plist に作った人の名前が入る。相手の名前に直す

## 入れる物の一覧

- Mac の Python 環境（runner の既定は `~/selenium_env/venv/bin/python`）と `pyyaml`
- Todoist の API トークンと、コメントの Webhook を受ける画面（`apps/jarvis-dashboard` を Vercel に置く）
- Slack の Bot（`SLACK_BOT_TOKEN`）と Webhook・Supabase（`JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`）
- launchd: `launchd/install_comment_dispatch_launchd.sh`（300秒おき）
- GHA の控え: `.github/workflows/comment-dispatch-failover.yml`（Mac が止まった時だけ）
- AI の処置に使うエージェント（Mac の中か Cursor の `CURSOR_API_KEY`）
