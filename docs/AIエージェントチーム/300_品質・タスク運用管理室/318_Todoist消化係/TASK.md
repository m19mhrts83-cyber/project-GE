# TASK — 318 Todoist消化係


## 2027-01-03 答え待ちを週1回のまとめに（アイテム380・orca task_a541500661b8）

- [x] 毎日の DM をやめ、週1回（月曜）に古い順で最大8件を1通にまとめ、番号で聞く（`cadence: weekly`・`weekly`）
- [x] 送り先は `#consult`。1通へのスレッド返信「1-残す 2-済み」を読み、複数の問いを取り込む（replies → watch_ask_picks の流れのまま）
- [x] 「同時3件」の物だけ。閉じない（auto_close: false の間は済み・やめるに bulk を付けず【完了確認待ち】）
- [x] 一度聞いた物・答えた物は次のまとめにも /313/bulk にも出さない。保留は 3日 → 7日（日付で数える）
- [x] 設定は1か所・【差し替え】の印・テスト追加
- [ ] ラス隊長が Orca の定時を作り直す（送信は月曜 10:45・返事読みは毎日 9:00 と 18:00。コマンドは PROGRESS.md）

## 2026-12-23 判断待ちの赤判定ずれ

- task_id: task_a19bc5bd76a1 / executor: codex / status: done（実装・ローカル検証完了。PRチェックは担当者が緑まで確認）
- 依頼・完了条件: 正常な判断待ちは🟡、締切間近だけ🔴。既存の障害通知を維持し、回帰テストと公開ガードを通してPRのチェック緑まで確認する。Slack送信・Todoist変更・マージはしない。
- 反映: #consult の判定を明示し、deadline 3日以内・超過だけ赤（しきい値は `config/todoist_318_notifications.yaml`）。予定日・滞留日数は赤にしない。処理失敗の #ops も赤を明記し、共通推定で緑が付くのを防ぐ。通知の再送条件・DMの滞留制御は変更しない。
- 検証: 318関連192件・KPI15件・Slack判定19件・318社員9件が成功（外部書込みなし）。Webhook整形→KPI読取りの黄維持、締切境界・設定差替え・障害時の赤を確認。

## 2026-12-21 松野さんの答えの反映（アイテム520）

- task_id: task_456785ff2e54 / executor: claude_code（Orca worker） / status: done（PR のチェック待ち）
- 答え: U2・U3・U6・U7 すべて A（#ai-hub「8番〜11番はAでいいです。」）。owner_decisions 2936〜2939（surface=slack・理由は空欄）。
- 反映: 段階を運用確認へ／#consult を件数1行に／n13〜n15 確定・30日動きなし一覧の読み方／① の材料の入口 `jarvis_todoist_318_work.py check` と定時の prompt 案（CLAUDE.md §6c）。
- 残り: ラス隊長の Orca 定時の登録（大佐・flow.json U8）。

## 2026-12-21 社員の具体化（アイテム520）

- task_id: task_f2a24d60a4e2 / executor: claude_code（Orca worker） / status: done（PR のチェック待ち）
- 依頼: 型（514・613・113）に合わせて流れ図を埋め、試運転（dry-run・送信なし・削除なし・お金なし）を1回。既に動いている所は作り直さない。
- やったこと: 毎朝10:30の本番が既にあるので実行コードは足さず、`run --dry-run`（state は /tmp の写し）を試運転にした。flow.json を実装・実ログで埋め、照合テストを追加。
- 試運転の結果（件数だけ）: result=success・writes 0/0/0・未完了178・候補37・変化なし40・/313/bulk 待ち15・週次へ47・DM 案3件。本番の history.json は不変。
- 完了条件: [x] flow.json の未記入なし [x] `scripts/tests/test_todoist_318_flow.py` が通る [x] 試運転の記録（/tmp・リポの外） [ ] 未決 U2・U3・U6・U7 の本人判断

## 2026-12-19 答え待ちDMの滞留制御

- task_id: task_f53f281d62b9 / executor: codex / status: done（実装・ローカル検証完了、PRチェック・指摘対応は継続）
- 決定: 送信済み未回答が10件超なら新規DMを見送る。送信72時間で既存の週次判断リストへ回し、再DMしない。遅れた番号返信は従来の表へ取り込む。
- 範囲: 318 の送信・取り込み・週次受け渡し・設定・定時手順とテスト。origin/main 取り込み済み。実DM送信・Todoist完了・削除・本番マージは実施しない。
- 完了条件: 閾値と日数を設定1か所に集約（差し替え印）。10/11件・72時間境界・週次掲載・遅延返信・再送防止のテストとPR。
- 検証: scripts/tests 3740件（7 skip）・社員tests 9件・public guard・diff check成功。本番台帳の照合では未回答15件（72時間経過7件、12/19 09:03 JST時点）。台帳は変更していない。マージ後の定時prompt差し替えは PROGRESS.md の先頭を参照。

## 2026-12-17 DM を番号返信へ

- task_id: task_952a7710bb5e / executor: codex / status: done（実装・ローカル検証完了、PR チェック待ち）
- 目的: 318 自前のリンク生成と案内を外し、問いID・replies・answer を維持する。共通部品・他ボットは変更しない。
- 完了条件: URL なしのカード、番号返信取り込み、scripts/tests・318 tests・public guard 成功。PR はマージしない。
- 検証: scripts/tests 3587 件（7 skip）、318 フォルダ 9 件、最新の対象テスト 33 件、public guard 成功。番号・言葉の replies、answer、未送信の旧カードも確認。

> 2026-12-05 313 を統合: 毎朝10:30 の runner が 313 閉じ漏れ検知（毎朝）と 313 週の整理（金曜）も回す。テスト `tests/test_stale_ops.py` の Runner313Test。

規格: [`30_共通Agentフォルダ規格_BCP`](../../30_共通Agentフォルダ規格_BCP_20261017.md)

| 項目 | 値 |
|---|---|
| task_id | orca task_1588877e6c3e（Phase 1・PR #582 マージ済）／task_becb7616c903（Phase 2・PR #585 マージ済）／task_0036d777fe4a（Phase 3 準備・PR #586 マージ済）／task_e8849b99d861（①自律実行） |
| agent_id | 318 |
| executor | claude_code（Miss Lemon・Orca worker） |
| status | done（PR レビュー待ち。マージはラス隊長が松野さんの了承後） |
| started_at | 2026-11-23 |
| finished_at | 2026-11-23 |

## 依頼

Phase 1 実装（読むだけ・抽出・変化なし除外・3分類・内部ログ・手動実行）。設計の正本は FlowForge flow_HMy15MUxWiSpw5QgAPYa_8e4（承認済み）。

## 完了条件

- [x] 開始チェック（停止スイッチ・排他・Todoist 接続・本人権限・90分・15件。①の作業着手は60分まで）。不成立は処理せず理由を記録
- [x] 1-1 採用済み基準・判断履歴の読込（313 の指紋照合を再利用・取得失敗は安全停止）
- [x] 1-2 抽出（313 の順位付けを直して再利用・読取失敗は失敗終了・最大15件＋古い物の拾い。期日ありの古い物は1日3件・古い順・30日は拾い直さない・変化なしで飛ばさない。設定は `config/todoist_318_pick.yaml`。アイテム590）
- [x] 1-3 変化なしの除外（件数・理由を内部ログへ・判断不能は保留）
- [x] 1-4 3分類（根拠・迷ったら②・大規模は印だけ）。AI 分類は Claude Code 実行内（追加 API なし）
- [x] 内部ログ（.jarvis_state/todoist_318/・保存失敗は正常完了にしない）と判定・報告案の保存
- [x] テスト `scripts/tests/test_todoist_318_triage.py`、実データで手動実行（読むだけ）
- [x] Todoist 書き込み・Slack 送信・定期起動の登録なし

## Phase 2 完了条件

- [x] ② → /313/bulk（既存の取り込み先 sync_meta・CleanupCard 形式）、313 20:00 との二重質問防止、本人回答の読み戻しと再判定
- [x] ③ → 312 今週の9件（既存の週次ピックの候補形式）
- [x] #consult 通知・#ai-hub 報告は案の保存（送信はフラグ）
- [x] 317 の【318】除外とテスト
- [x] 実データの掲載・送信はしない（`--publish`／`--send-slack` は松野さんが朝に決める）

## Phase 3 準備 完了条件（有効化はすべて松野さんが朝に決める。全部既定オフ・未登録）

- [x] 【318】コメント反映（ノード5-1・5-2）: 内部ログ保存成功後・変化のある件だけ・同一内容／同一処理IDの重複確認・応答不明は照合まで再送しない・完了／削除／期限変更はしない。`--write-comments` の時だけ
- [x] 317 の除外を前提にテスト（除外が外れていたら書かない）
- [x] 10:30 の準備: launchd の plist を未登録の雛形で置く（load しない）。313 の 0.5 との排他の取り決めを実装。移管手順書（止める順番・戻し方）
- [x] 313 の予定タスク `todoist-daily-313` は変えない
- [x] ①自律実行は作らない。① の「やる予定の内容」を内部ログに記録
- [x] CLAUDE.md・TASK.md・PROGRESS.md（先頭に朝に決めること）

## ①自律実行 完了条件（既定オフ。有効化は松野さんが朝に決める）

- [x] ノード2-1: ①分類だけ。採用済み基準と作業範囲（work_scope）を確かめ、調査・資料確認・文面下書きまで。成果物は `.jarvis_state/todoist_318/work/`（git 管理外）。コード修正・PR・他エージェント依頼はしない。60分・5件。途中なら進捗・成果物・残作業を記録。大規模は週次へ。Todoist は閉じない
- [x] ノード2-2: 始める前・取り込む直前に安全条件を確かめる。承認が要る操作は②、本人操作は③。停止スイッチ・時間上限で新しく着手せず、中断点で保存。承認待ちは自動で再実行しない
- [x] 追加の有料 AI API なし（材料出し → Claude Code → 結果取り込み）
- [x] `--execute-auto` の時だけ。テスト。実データは dry-run で「やる予定」まで
- [x] CLAUDE.md・TASK.md・PROGRESS.md・移管手順書の「①の可否」

## 成果物

- `scripts/jarvis_todoist_318_triage.py`・`scripts/jarvis_todoist_318_handoff.py`・`scripts/jarvis_todoist_318_comment.py`（Phase 3 準備）・`scripts/jarvis_todoist_morning_slot.py`（朝枠の排他）・`scripts/jarvis_todoist_318_work.py`（①自律実行）
- `config/todoist_318_criteria.yaml`
- `launchd/com.matsunoma.jarvis.todoist-318.plist.template`・`launchd/jarvis_todoist_318_runner.sh`・`launchd/install_jarvis_todoist_318_launchd.sh`・`launchd/uninstall_jarvis_todoist_318_launchd.sh`（未登録）
- `scripts/tests/test_todoist_318_triage.py`・`test_todoist_318_phase2.py`・`test_todoist_318_phase3.py`・`test_todoist_318_auto_exec.py`
- このフォルダの `CLAUDE.md`・`PROGRESS.md`・`flow.md`・`移管手順_10時30分.md`

## メモ・障害

- 手動実行の結果は `PROGRESS.md`（件数だけ）
- 2026-11-27 分類基準の直し（件119の1・62_聞く基準）: ②は影響大・お金・対外送信・削除・取り返せない・舵取りだけ。印なしは①。残りは次の行
- 2026-11-27 件119の2〜5: 上限15件・90分（①の作業着手は60分）／古い物を毎回6件拾う／②止まりは7日ごとに済み検出／済み検出（根拠つき「済みらしい」コメント・大佐向け一覧 done_likely。318 は close しない。2026-12-23〜根拠は Orca の done・GitHub マージ優先で「何に関係するか」の短い文つき）。dry-run（11/27 の実データ・state の写し）の件数は PR 本文

- [x] 失敗時に #ops へ1行通知し、定時 runner が保存前の異常終了と送信漏れを補完する。
- [x] Todoist で30日動きのない未完了タスクを大佐向けの内部一覧に出し、新規・継続・未確認を報告する。

## 答え待ちの番号選択 DM（2026-12-09・アイテム380・orca task_eee93919fdf0）

- [x] 現状を数字で確かめる（PROGRESS.md の先頭の表。本当の答え待ち 19・滞りの理由＝読み戻し漏れ）
- [x] 答えの読み戻し漏れを直す（待ちのうち消えた物・答え済みの物を毎回外す）
- [x] 毎朝、答え待ちの古い順に1件（12/23〜・per_day）を番号選択 DM（1件1通・関係と選択肢つき。題だけで出さない）
- [x] DM の前に 313 週の整理の A に当たる済みは先に閉じて報告で知らせる
- [x] DM に出した物は /313/bulk・翌日の DM に重ねない。7日答えが無ければ保留で聞き直さない
- [x] 答えを owner_decisions と Todoist コメントに残す。close は既存の reflect（本人が選んだ物だけ・削除しない）
- [x] 個別設定は `config/todoist_318_watch_ask.yaml` の1か所（【差し替え】の印）
- [x] テスト `scripts/tests/test_todoist_318_watch_ask.py`
- [x] ~~Slack アプリに im:history を足す~~ → ボットの道（orca_bot）へ乗せ替えて不要（12/9・orca task_3915d6a1c9ea）
- [ ] ラス隊長の Orca 定時「318 答え待ちDMの送信」を作る（コマンドは PROGRESS.md）
- [ ] 本番の DM 送信はマージ後の翌朝 10:30 の定時から（権限が入っていれば）


## 2026-12-21 人に渡せる作り（D）

- task_id: task_fe23a36bc319 / executor: codex / status: done（資料更新・ローカル検証完了。PRチェックは担当者が継続確認）
- 依頼: CLAUDE.md に指定の2節を追加し、手書き部分の個人設定を config/personal.example.env の変数名で案内する。
- 完了条件: 313・314・318 を1本のPRにまとめ、公開ガードとPRチェックを確認。マージ・定時変更・本番操作はしない。
- 検証: 3本の指定見出し・変数登録・見本へのリンク・シェル構文・自動生成ブロック保持、diff check、公開ガードが成功。実行コード・本番設定は変更していない。
