# 511 問合せ催促の下書き・個別了承

2026-12-19本人決定：返事待ち7日で1物件1回。催促後さらに7日返事なしなら見送り候補の報告だけ。
同日追加決定：催促の下書きは1日5件まで。超えた分は返事待ちになった日が新しい順に5件、残りは翌日以降。
同日「登録する」（アイテム505）：毎朝 08:10 JST に GHA `inquiry-reminder-daily.yml` で `--apply`（下書き・予約・#report の了承ボタンまで。送信はしない）。

## パッケージ化の3点

1. **差し替え・個別設定**：`apps/jarvis-dashboard/data/inquiryReminderPolicy.json`。待ち日数、催促後の日数、上限1回、1日の下書き上限（`dailyDraftLimit`、既定5）、除外状態、本文をPython/TypeScriptで共有。
2. **差し替え・環境アダプタ**：`scripts/jarvis_kurashift_re_inquiry.py` のDB/Gmail接続・アカウント判定と、既存メール窓口の署名・Gmail送信・Slack投稿を再利用。秘密や宛先を新たにコードへ埋め込まない。
3. **差し替え・操作説明**：この文書。`scripts/jarvis_inquiry_reminder.py` を朝の定時（下の「定時」）から呼ぶ。

## 操作

既定または次のコマンドはDB読取と件数表示だけ。Gmail接続・下書き・Slack投稿・DB更新をしない。
既存の環境変数が入ったPython環境で実行する。

```bash
python scripts/jarvis_inquiry_reminder.py --dry-run
```

`--apply` は下書き・予約・報告を作るが送信しない。本番では下の定時だけが実行する（手で `--apply` しない）。

## 定時（2026-12-19 登録）

- 場所：GitHub Actions `.github/workflows/inquiry-reminder-daily.yml`。511 の返信取込（`kurashift-re-daily-inquiry.yml` 07:30）と同じ Gmail・Supabase の Secrets を使う。
- 時刻：毎朝 08:10 JST（cron `10 23 * * *`）。GHA の遅れは Mac の定刻キック（`config/gha_precise_kick.yaml`）が 08:10 に起こし、遅れて来た schedule は `_kick-guard.yml` が skip する。
- 実行：`--apply`。上限は設定ファイルの `dailyDraftLimit` のまま（日本時間の同じ日に二度走っても枠は増えない）。
- 止める：repo 変数 `JARVIS_INQUIRY_REMINDER_DISABLE=1`。試しに数えるだけなら Actions の手動実行で `dry_run` に印。
- 見張り：失敗は `jarvis_ops_fail_watch.py`、30時間走らなければ `config/freshness_slo.yaml`（`gha_inquiry_reminder`）。
- DB：状態・時刻の列（`inquiry_status / inquiry_sent_at / inquiry_thread_id`）と triage の列は本番に適用済み（12/19 読取で確認）。催促の記録は `summary_json` に入るので migration は不要。
- 登録前の本番 dry-run（12/19）：候補57件→本日5件・翌日以降52件、日時不明2件は対象外、見送り候補0件。
7日は送信時刻から168時間。状態と時刻は列を優先し、列未適用環境はsummary_jsonを読む。
日時不明・タイムゾーンなしは対象外として件数表示。全件を固定順でページングする。
`awaiting_reply` と `overdue_7_days` は見送り・購入済みと113対象を除いた対象集合の件数。

- 1日の下書き上限：日本時間の同じ日に `reserved_at` が付いた予約（下書き途中・失敗も含む）を数え、残り枠だけ作る。対象が上限を超える日は `inquiry_sent_at` が新しい順（同時刻はID順）に選び、残りは翌日以降の実行で同じ順に回す。予約前に止まった候補（返信あり・同一物件の予約済み等）は枠を使わず次の候補で埋める。日時不明・タイムゾーンなしは従来どおり対象外。
- dry-runは `daily_limit / daily_used / today_planned / deferred`（上限・本日使用済み・本日作る予定・翌日以降へ回す件数）も出す。
- 113こんぶの内見 `requested / scheduled / done` はこの催促から除外。dry-runに除外数を出す。内見日時の催促は113のまま。
- 同一物件の既存fingerprint（なければ既存重複判定関数）から一意のtriage IDを作る。予約記録や同じtriageがあれば追加下書きを作らない。
- Gmailスレッドに既に相手のメールがあれば下書きを作らない。元の送信先・件名・Message-IDを使い、`threadId / In-Reply-To / References` を保つ。複数宛先・解決できないヘッダは作らない。
- `summary_json.inquiry_reminder` に `reserved_at / drafted_at / draft_id / triage_id / state` を記録。下書き作成日を送信日として扱わない。
- `triage_items.payload.inquiry_reminder` に下書き・アカウント・スレッドの照合情報を保存。既存メール要対応と同じ署名リンクから、本文を開いて「この内容で送信」を押す。GET・Slackリンク展開だけでは送らない。
- #reportは候補数＋各1通の確認ボタン。最大10通ごとに分け、報告済みカードを毎日再掲しない。催促候補も見送り候補も0なら投稿しない。
- 確認画面の本文・宛先・名義が予約した内容と違えば送らない。文面の編集はこの版では照合待ちになるため、下書きと台帳を照合してから再確認する。
- 送信直前にDBの返信・見送り・113状態、Gmailの新着メッセージ、Gmail下書きの変更を再確認。物件とtriageの比較更新で並列処理・二重タップを止める。
- 既存の`sendGmailViaEnv`で名義・宛先ガードを通し、了承されたGmail下書きIDの1通だけ送信する。新しいHTTP送信エンドポイントや自動送信ジョブを作らない。
- 送信日時・GmailメッセージIDをtriageと物件の両方に記録。初回の `inquiry_sent_at` は保つ。
- 催促後さらに7日ならGmailも再確認し、見送り候補を1行だけ報告。物件statusは変えず、2通目は作らない。

## 古い問合せ・別スレッドの返事（2026-12-26 の直し）

- 判断デスクに 12/19・12/20 の催促8通が残り、うち7通は元の問合せが 8/26〜10/27（59〜121日前）だった。返事待ち7日の条件だけで、上限が無かった。
- `maxInquiryAgeDays`（設定ファイル・既定30日）を超えた問合せは `too_old` として下書きを作らない。dry-run に件数が出る。本人の了承済みの「7日で1回」に上限を足したので、数字は本人の判断で変える。
- 案件のメール自体が自分の問合せの受付控え（自動返信）なら `receipt` として催促しない（2026-12-27）。`JARVIS_RECEIPT_GUARD_DISABLE=1` で元に戻る。
- 下書きの前に、問合せ先のアドレスから問合せ後に**別のスレッド**でこの問合せへの返事が来ていないかも見る（`sender_replied_elsewhere` で見送り）。数えるのは References / In-Reply-To が問合せの Message-ID を含むメールか、件名（Re: を外す）が同じメールだけ。同じ会社の別物件の返事・お知らせメールは数えない（12/26 点検: 1件は別物件の返事だった）。
- 別スレッドの検索は1ページ100件で次のページも見る（最大5ページ＝500件）。以前は20件だけで、お知らせメールの多い送り元では返事を取りこぼすことがあった。
- `excludedStatuses` に `archived` を足した（12/26）。重複の取り込みで `archived` になった問合せが「動いている問合せ」に数えられ、催促の候補・件数に入っていた。
- trade-desk の「神大家フォーム送信した」「掲載ページで問合せ」ボタンも `inquiry_sent_at`（列と summary_json）を書く（12/26）。以前は submitted_at だけで、催促では「日付不明」になっていた。判断履歴のイベント（`inquiry_kamiooya_form` / `inquiry_listing_web`）の記録に失敗した時は、応答の `event_error` と画面に出す。`inquiry_listing_web` を許可するマイグレーション `20261226_kurashift_re_deal_events_listing_web.sql` が要る（本番への適用は人の了承の後）。
- 同じ会社の別担当の返事も見る（12/27）。宛先のドメインが会社のもの（フリーメール・ISP でない。判定は `jarvis_vendor_url_lib.email_host`）なら、そのドメインとの送受信（こちらから送った物も）を見る。数えるのは上の参照・件名の一致に加えて、件名に同じ価格（「NNN万」、前に数字が続かない）と題名の地名の漢字3字が両方ある物。別物件・お知らせは数えない。Gmail の検索の部分一致で混じった別ドメインは、From/To/Cc を見直して除く。フリーメールの宛先は従来どおり同じアドレスからの返事だけ。
- 作り済みの下書き（了承待ち）は自動では消さない。畳む時は triage の `status` を `skipped` にし、`payload.inquiry_reminder.folded`（日時・理由・前の状態）を残す。戻す時は `status` を `pending` に戻し `folded` を消す（再掲したい時は `report_started_at` も消す）。Gmail の下書きはそのまま残る。

## 失敗と照合

予約後の下書き失敗は `creating`、送信開始後の失敗は `sending` を残す。自動で解除・再送しない。
報告も `report_started_at / pass_report_started_at` を先に記録し、タイムアウト時の重複投稿を避ける。
結果不明・記録失敗はエラーにし、Gmail下書き/送信済み、triage、物件の日時とIDを人の了承の下で照合する。
記録だけ直す場合もsummary_jsonの他のキー・既存返信状態を残し、比較更新する。送信結果が不明なまま予約を消さない。
Slack報告の開始印があるのに届いていないことを確認した場合だけ、該当印を解除して再報告する。
署名リンクの期限切れも同じ手順で再報告。古いリンクが送信済みの物を再送することはない。

## ログと止まり方（2026-12-20 初回失敗の後）

- ログは理由コードだけ出す（宛先・件名・物件名・例外の本文は出さない）。
  - `reminder_skip:<理由>`：予約前の見送り。エラーに数えず、枠も使わない。理由は `thread_has_reply`（相手の返信あり）・`unresolved_reply_headers`・`thread_already_followed_up` など。
  - `reminder_error:<工程>:<型>[:<コードかHTTP状態>]:reserved|not_reserved`：工程は `read_deal / gmail_auth / read_thread / reserve / triage_insert / gmail_draft_create / verify / record_ready`。`reserved` は予約済みで人の照合が要る。
- Gmail のスレッドが無い問合せ（別経路で送った物）は `no_thread` として最初から候補に入れない。dry-run にも件数が出る。
- 終了コード：エラー（上の `reminder_error`）が1件でもあれば 1（見張りに出すため）。作れた下書きと報告はそのまま残る。見送りだけなら 0。
- 1日の上限は予約の数で守る。見送りが多くても予約は上限まで。

### 照合で止まった予約の戻し方（`--reconcile`）

予約後に照合で止まり、`creating` のまま下書きIDが無い物を Gmail の下書きと突き合わせる。
スレッドに下書きがちょうど1通、予約した宛先・件名・本文・返信先と同じ、相手の新着なし、の時だけ `ready` に記録する。
送信・下書きの作り直し・Slack 投稿はしない。記録された物は次の朝の定時で #report に了承ボタンが出る。

```bash
python scripts/jarvis_inquiry_reminder.py --reconcile
```

本番の記録（`--apply`）は本番データの書き換えなので、人の了承の後に GHA の手動実行（`reconcile` に印）で行う。

2026-12-20 初回：長い Message-ID が Gmail から読み戻す時に折り返され、`In-Reply-To` の比較が空白1字で外れて、作れた下書き5通が全部 `creating` で止まった。比較は空白を詰めて行うよう直した。下書き自体は正しかった（照合の dry-run で5通とも一致）。

## 検証

Pythonの境界日・ページング・返信除外・dry-run無更新・下書きヘッダと、メール窓口の個別了承・二重タップ・Gmail下書き改変・新着返信・送信結果不明・台帳保存失敗をモック検証する。
本番の件数は最終報告に件数のみ記す。実名・業者名・価格・本文を公開PRやdocsへ残さない。
