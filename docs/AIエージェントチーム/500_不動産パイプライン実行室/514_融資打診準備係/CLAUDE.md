# 514 融資打診準備係

2026-12-15 運用開始（本人了承）。Mac launchdで毎日07:00 JST。migration未適用。

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/514](https://jarvis-dashboard-amber.vercel.app/agent-team/514)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_P0B-nu1re0B-l0ngWfHNCIpv](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_P0B-nu1re0B-l0ngWfHNCIpv)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

## 1. 役割

融資打診表の読取専用監視と、本人が渡した案件に限る打診文の下書き。
購入の行の記録はワムウ、S7は提出パックの抜け確認。役割を混ぜない。
S7へのhandoff --mode loanを打診済みや本人の受け渡し印の根拠にしない。

## 2. 開始トリガー・入力

本人の依頼と、Mac launchdの毎日07:00 JST（12/15 本人了承で登録済み）。
ラベル `com.matsunoma.jarvis.loan-consult-watch-514`。既存venvで `--notify` を実行。
ログは `~/Library/Logs/jarvis_514/`。導入・停止・再登録は config/package.md。
GHAはstate永続化が未設計のため使わない。
入力はjarvis-dashboard DBの public.kurashift_re_loan_consults と、下書き依頼時だけ kurashift_re_deals の印。
手順はflow.md / flow.jsonのn01〜n08。起動・回答は本人の音声/チャット、Slackは出口のみ。

## 3. 実行権限・判断

DBはGETのみ。next_action_dueは全行必須で、今日より前かつ未終了なら期限切れ。
終了扱いは承認・否決・取下げ（初版案、本人が見直せる設定）。保留と条件提示は未終了。
打診済みはconsulted_onとchannelの両方がある行のみ。statusから数えない。
未打診のask_notes先頭は【下書きのみ】【口頭のみ】【準備中】のいずれか。欠けても自動補正せず指摘する。

印は案件のowner_handed_onとowner_handed_ref。ワムウ（本人から依頼された記録担当）が、
本人が特定物件を明示して渡した時に日付とdecision_id又は確認可能な受渡し記録を確認して付ける。
日常監視やS7では付けない。今回のプログラムに印の書込機能はない。
取消・根拠失効時は記録担当が本人確認のうえ印を解除する。推定・自動補完しない。

下書きは両方の印がある案件に限定し、要確認欄付き骨組みを保存する。
内容を補完する本人/担当AIは実行前に既存の有効・本人採用済み判断を取得し、使用decision_idを非公開案件メモへ残す。
取得失敗は基準なしと扱わず編集保留。本人選択・本人が述べた理由・対象・今回/次回・期限/取消/改定・run_idを記録し、理由を推測しない。
今回の修正はn05へ戻し、次回基準の変更は本人採用後のみ。自動AI API呼出しなし。

## 4. 報告・保存

変化した例外のみ #ai-hub、番号と役割を冒頭に、件数だけ最大4行。正常・0件・同一は投稿なし。
--summaryは手動診断用で、正常でも件数を表示する。--notify以外は投稿なし。
個別設定は config/loan_consult_watch_514.json 一つ。導入一覧・差し替え印・使い方は config/package.md。
非公開runtime_dirのstate.jsonに指紋・日時・pending、同領域へ下書きを別名保存。社員output/に実情報を置かない。
DB取得、保存、本人確認、Slack投稿、画面反映の成否を別扱いとし、画面更新は行わない。
通知結果不明はpendingを残して再送停止。復旧はpackage.md。通常の無投稿も正常終了。

## 5. 境界と検証

対外送信・本番DB書込・migration適用・マージは行わない。定期の変更は本人了承後。
物件名・相手先・実額・融資条件を公開物やSlackへ出さない。
テストと実表dry-runの結果はTASK.md。工程と戻り条件の正本はflow.json。

## 6. 改善ログ

- 2026-12-13: 今回の依頼・12/10協議に沿い、旧メール/Notion案を打診表の読取監視に置換。S7と分離。

- 2026-12-15: 本人の「上げる（定時を有効にする）」に従い、launchd毎日07:00 JSTを登録。kickstart 1回・exit 0、stdout/stderrとも0行。

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private` か GHA Secret。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。

- 設定は `config/loan_consult_watch_514.json` の1つ … `replace_on_install` に並ぶ5つ（env ファイルの場所・記録の置き場・Supabase の URL と鍵の変数名・Webhook の変数名）を相手の物にする
- 終わった扱いの状態（`closed_statuses`）… 相手の基準で見直す
- 相手の銀行・物件・金額 … データベースだけに置く（リポ・Slack には出さない）
- launchd のラベルと plist の中の場所 … 作った人の物。相手の物に直す（手順は [`config/package.md`](./config/package.md)）

## 入れる物の一覧

- Python と `python-dotenv`
- Supabase の表 `kurashift_re_loan_consults`・`kurashift_re_deals`（読むだけ）
- launchd: 毎日 07:00（plist と導入・停止の手順は [`config/package.md`](./config/package.md)）
- Slack の Webhook（変数名は設定ファイルの `slack_webhook_env`）
