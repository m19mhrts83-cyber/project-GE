# 神・大家さん倶楽部 AIナビ（サーバー側の部品）

本番の画面は Raimo のミニアプリ。画面の正本は
`215_kamiooya/C1_cursor/1c_神・大家さん倶楽部_AI推進/神・大家さん倶楽部情報Q&Aチャットボット/`
（`index.html`・`app.js`・`style.css`・API 定義）で、反映は同フォルダの `scripts/publish_raimo_1346.py`。

このフォルダに残すもの:

- `supabase/functions/` … Edge Functions（raimo-auth・semantic-search・community-attachments・qa-analytics・qa-search-log・srt-ingest）
- `supabase/migrations/` … データベースの変更（本番への適用は `kamiooya-qa-release` のワークフローか手作業。PR では当てない）
- `lib/` … Edge Functions とテストが使う共通部品
- `tests/` … `npm test`（または `node --experimental-strip-types --test tests/*.test.mjs`）
- `data/knowledge.csv` … ローカルの参照データ（`scripts/jarvis_kurashift_deal_advice.py` が読む）

運営と共有の Dropbox（`01_westudy/03_神大家AIナビ/01_ソースコード`）へ、このフォルダと画面の正本・本番反映スクリプトを毎週日曜 11:00 に書き出す（2026-12-11、第5回運営協議の決定）。
仕組みは `scripts/kamiooya_navi_dropbox_backup.py`・`config/kamiooya_navi_dropbox_backup.yaml`・launchd `com.matsunoma.kamiooya-navi.dropbox-backup`。
`.env` 類・鍵・会員データ（`data/`・`state/` など）は入れず、書き出した後に秘密・メール・電話番号の形を走査して、出たら置かずに止める。運営向けの説明は `docs/神大家AIナビ_Dropboxバックアップ_README.md`。

旧 Next.js 版の画面と API（2026-11-28 まで `app/` にあった）は使っていないため消した。
`vercel.json` は自動公開を止めたまま残す（このフォルダを Vercel が build しないように）。

## 運用メモ: 講座動画探し（スイッチ `video_finder`、PR #709 の続き）

2026-11-28 に本番で使える状態にした記録（会員情報・鍵は書かない）。

- 本番（東京プロジェクト）の `semantic-search`（v6）と `raimo-auth`（v11）はどちらも #709 のコード（`video_finder`）を含むことを関数本体で確認した。再 deploy は不要だった。
- スイッチ表 `qa_feature_flags` の `video_finder` を `owner`（名指し1人）→ `admins`（管理者・master_admin の役割の人全員。`lib/featureFlags.ts` の STAFF_ROLES）に変更。会員全体（`all`）には広げていない。
- 確かめ: gateway 証明（`X-Gateway-Proof`）で本番 `semantic-search` に `video_finder:true` で「公庫について解説している講座の動画を探して」を1回投げた。回答の最初に「公庫」がタイトルに入る5件（先頭が「【実践】公庫の基本を知る」）が出た。検索ログ `app_qa_search_events` に確かめ分は1件（session_id `verify-709-20261128`）。
- 注意: `~/git-repos/.env.jarvis_private` の `SEMANTIC_SEARCH_URL` は移行前の旧プロジェクトを指していて、確かめには使えない（東京の `/functions/v1/semantic-search` を使う）。
- 全員に広げる手順（松野さんの了承後）: `update public.qa_feature_flags set stage='all' where feature='video_finder';` 戻す時は `'admins'` または `'off'`。

## 講座名・レッスンURLを指定した要約（準備、2026-12-02）

`named_lesson_summary` は `video_finder` とは別の段階公開スイッチ。
「探して」型でない要約依頼は従来の動画探しを通らず、意味の近い別動画だけを選ぶ場合があった。
字幕の区切りが少ないことだけでは、字幕欠落の根拠にならない。

- raimo-auth が本人のスイッチを確認し、許可された質問だけ semantic-search に渡す。ブラウザからの申告は採用しない。
- 正確な講座タイトル（表記・空白・記号を正規化）、引用符内のタイトル、WeStudy の `https://westudy.co.jp/lesson/...` を講座一覧と照合する。意味検索や質問の言い換えより先に行う。
- 特定したレッスンの全動画を時刻順に読み、その字幕だけを回答根拠にする。6万字・160区切りを超える場合は全体から抜粋し、その旨を表示する。通常の600字切り詰め・lite用15区切りの上限は適用しない。
- 複数レッスンに合う、指定が見つからない、字幕が無い場合は説明と確認を返す。別動画やオプチャで補完しない。字幕の誤りや網羅性についても断定しない。
- スイッチ対象者は共通回答キャッシュを読み書きしない（旧回答の再利用・試用回答の会員への混入を防ぐ）。通常検索・fast は対象外で、意味検索・deep が対象。
- 12/11 会員全員へ（松野さん了承、スイッチ `all`）。全員の質問を使い回しから外すと費用が増えるので、使い回しを読まないのは要約の依頼らしい質問（URL・かっこの題名・「要約」「まとめ」）だけにした（`mayBeNamedLessonRequest`）。講座を指定した答えは semantic-search が `namedLessonSummary: true` を付け、使い回しに保存しない。

本番反映は本人の了承後に行う。PR作成・マージだけではDB・Edge関数へ反映されない。

1. 東京プロジェクトへの接続と `answer_feedback.owner_ids` が正しい本人だけであることを確認する。空なら機能は誰にも出ない。
2. 承認済みコミットから `kamiooya-qa-release.yml` を実行し、migration に `20261202_qa_feature_named_lesson_summary.sql`、functions に `semantic-search,raimo-auth` を指定する。migration は既存ownerのみコピーし、reviewerは空、stage=ownerで追加する（既存行は上書きしない）。
3. 本人で講座名指定・URL指定・見つからない指定を確認し、一般会員では新しい分岐に入らないことを確認する。検索ログの `meta.named_lesson_summary` と `used_sources` で別講座が混じっていないことを確認する。
4. この変更にRaimo画面・API YAMLの更新は不要。戻す場合は `named_lesson_summary` を `off` にする。全員への拡大は別途了承を得る。

字幕を取り直す必要がある場合は、実尺・VTTの末尾・DB本文を比較してから判断する。
既存 `jarvis_westudy_whisper_fallback.py` は字幕ゼロだけを対象にするため、字幕あり動画にはそのまま使えない。
ローカルの `EmbedResolver`・`download_audio`・`Transcriber` で別版を準備できるが、原本は残す。
既存取込は字幕ハッシュが変わると停止する仕様なので、取り直した版の登録はバックアップ・旧チャンクの扱い・再埋め込み費用を確認した別の承認作業にする。

## 融資情報1・2をチャットの答えから外す（2026-12-09 第5回運営協議・12/10 運営「一旦はAで」）

**A（12/10 運営）: チャットの答え（semantic-search の根拠集め・Raimo 側 AI 回答）からは外し、検索タブのキーワード検索一覧には出す**（WeStudy のコミュニティ検索と同じ。「検索はできる。ただし AI で要約・一覧化はできないようにしている」）。

**12/15 から会員全員（12/14 23:05 運営「全体にリリースお願いします」、12/15 松野さん了承）。** `LOAN_POLICY_STAGE='all'`・`APPLY_LOAN_FORUM_SQL=True`。12/9〜12/14 は管理者の役割（admin・master_admin）を持つ人＝運営・松野さんだけだった。共通回答キャッシュの鍵は `qa-cache-v4` に変え、それまでの会員向けの使い回し（融資情報1・2を含み補足なし）を読まない。

- 全員に広げた手順（12/15 実施）: `lib/loanForum.ts` の `LOAN_POLICY_STAGE` を `'all'` にする（1行）。あわせて `scripts/jarvis_kamiooya_release_definition.py` の `APPLY_LOAN_FORUM_SQL` を `True` にすると Raimo の AI 回答（`sendMessage*` の道だけ）の検索からも除く。検索タブの一覧（`listComments`・`/comments-page`）には SQL を入れない。反映は `semantic-search,raimo-auth` の deploy と `publish_raimo_1346.py`。
- 判定の道: raimo-auth が `/features` に `loan_policy` を足す（画面の注意書き）・意味検索に `loan_policy:true` を付ける。検索タブの一覧と `/comments-by-id` は誰にでもそのまま出す（12/10 A）。運営・松野さんの答えは会員の共通回答キャッシュに入れない。
- Raimo の AI 回答（fast 等、`sendMessage*`）は Raimo 側の SQL で除く（12/15 から `APPLY_LOAN_FORUM_SQL=True`）。

コミュニティの「融資情報1」「融資情報2（不動産会社提携ローン）」は、AIナビのQ&Aの根拠に使わない。DBの行は消さず、読む側で除く。資金調達ほか他のトピック・講座動画の字幕は今までどおり。

- 正本: `lib/loanForum.ts`（分類の先頭一致・融資の質問の判定・末尾の1行の文言）。
- 検索タブの一覧: 外さない（12/10 A）。12/9〜12/10 の間は運営・松野さんだけ raimo-auth で外していた。
- Q&A: `semantic-search` が意味検索で拾った投稿の分類を引き、融資情報1・2を除く（引けない時は投稿を使わない）。グルコン融資一覧（`glucon_loan_table`）もフォーラムの投稿は使わず字幕だけで作る。
- 融資の質問（`isLoanQuestion`＝最新の融資情報を求める `isLoanInfoRequest`＋事例・体験の `isLoanCaseRequest`）: 12/13 運営依頼で、成果報告を指定していない質問（「最新の融資情報を教えて」「最新の○○銀行の金利は？」「融資情報1を一覧にして」）も含め、すべて成果報告など通常の検索（融資情報1・2は除く）から答え、末尾に1行 `LOAN_CASE_FOOTER`（「コミュニティの「融資情報」は、神大家さん倶楽部の会員の皆さまだけで共有している大切な情報のため、AIナビのチャットではお答えしていません。会員サイトのコミュニティでご確認ください。」）を添える。該当する事例が無い時は `LOAN_CASE_NOT_FOUND`（「該当する成果報告は見つかりませんでした。」）＋同じ1行。12/9〜12/11 の決まった文面（「AIナビのチャットではお答えしていません…」＋持ち出し禁止の文）と回答AIの印 `[[LOAN_INFO_EXCLUDED]]` はやめた。講座動画の中の融資の話は対象外（字幕から答える、補足なし）。検索の記録の meta に `loan_case_footer: true`。
- 12/14 16:04 運営指定で `LOAN_CASE_FOOTER` を「コミュニティの「融資情報」は、神大家さん倶楽部の会員の皆さまだけで共有している大切な情報のため、AIナビのチャットではお答えしていません。会員サイトのコミュニティでご確認ください。」に統一。
- **反映の注意（12/14 の取りこぼし）**: チャットの答えは `raimo-auth` が `semantic-search/handler.ts` を取り込んで同じ関数の中で作る（`raimo-auth/index.ts` の `semantic:handleSemanticSearch`）。`handler.ts`・`lib/loanForum.ts` など semantic-search 側を直した時は、`semantic-search` だけでなく **`raimo-auth` も必ず deploy** する。#1098/#1099 は semantic-search だけ deploy したため、チャットは 12/11 版の決まった文面のままだった。
- 文面の差し替え: 末尾の1行は `LOAN_CASE_FOOTER`、事例なしの文は `LOAN_CASE_NOT_FOUND`（`lib/loanForum.ts`）、画面の札の文言は `app.js` の `MEMBER_NOTICE_TEXT`。それぞれそこだけ変える。
- 共通回答キャッシュの鍵を `qa-cache-v3` に変えた（会員にも外していた間の使い回しを読まない）。
- 本番反映: Edge Function `semantic-search,raimo-auth` と、Raimo の画面・API（`publish_raimo_1346.py`）の両方。

## 申込シートとの照合で自動承認・退会/滞納の停止（案A、2026-12-09 第5回運営協議）

会員から見た流れは一本（12/7 松野さん）: 新規作成 → 「登録を受け付けました」メール → 申込シートと照合できればすぐ、できなければ運営の承認後に「登録が承認されました」メール → ログイン。画面では書き分けない。

- 照合キー: 会員番号＋メールアドレス（申込フォームのメール＝AIナビ新規登録のメール。WeStudy のメール・氏名・都道府県・電話は使わない）。正本は `lib/applicationAccess.ts`。
- 読む物: オレンジフォーム連携の申込シート（運営が 12/9 に estate アカウントへ共有）。シートの ID は公開リポに置かず `~/git-repos/.env.jarvis_private` の `KAMIOOYA_APPLICATION_SHEET_ID`。
- 同期: `scripts/kamiooya_application_sync.py`（Mac の launchd、毎日 0:05 JST・`launchd/install_kamiooya_application_sync_launchd.sh`）。Supabase の `qa_application_entries` には平文を置かず、キーのハッシュ・ステータスの振り分け・シートの文言・登録日だけ。見出しが無い・前回より2割以上減った時は書かずに失敗（2回続くと #ops）。
- ステータスの文言（**12/10 運営が案1で了承した決定版**）: 空欄＝まだ承認しない／「支払い済み」＝承認（paid）／「滞納」＝翌月1日に停止（unpaid）／「退会」＝翌月1日に停止（withdrawn）。`config/kamiooya_application_status.json` の1か所で差し替える。空欄は通常の「承認前」として件数だけ出す。表に無い文言は「想定外」で、自動承認も停止もせず管理画面に注意を出す。
- 自動承認: `raimo-auth` の新規登録（`/auth/register`・`/auth/reregister`）で、一致＋支払い済み かつ 同じ番号の承認待ち・承認済みがいない時だけ。スイッチ `auto_approval` が段階を決める（今は `all`）。旧「名簿一致で即承認」（Raimo の `register-roster`＝WeStudy の members 表）は gateway で止め、通常の登録に回す（11/25 決定「作り直しの中で直す」）。
- 停止: 退会・滞納は、変わった日（同期で初めて見た日）の翌月1日 0:00 JST からログイン・利用とも止める（`membership_stopped`）。支払い済みに戻れば再開。管理者・運営と、シートに無い既存の利用者は止めない。表が読めない時も止めない。
- 管理画面: ユーザ一覧に「申込シート」欄（シートの文言＋停止の日）、上に「先月の申込・有効・停止予定・停止中」の件数と注意（先月0件・想定外の文言・読み込みが36時間以上止まっている）。承認待ちは「申込シート一致・支払い済みの人を選ぶ」で選んで一括承認できる。AIナビ上の個別削除は作らない。

### 取り込みのたびの自動承認（2026-12-21 松野さん決定）

登録時点で「支払い済み」でなかった人も、後でシートが「支払い済み」になれば人が押さずに承認する。

- 仕組み: `scripts/kamiooya_application_sync.py` が取り込んだ後に `scripts/kamiooya_application_auto_approve.py` を呼ぶ。Raimo の承認待ちを読み、登録時の `autoApprove` と同じ条件（会員番号＋メールが支払い済みに一致・承認待ちに同じ番号が複数いない・同じ番号の承認済みがいない・スイッチ `auto_approval`）に合う人を承認し、同じ承認メール（`/notify/approval`）を送る。条件が TS と同じことは `tests/applicationAccess.test.mjs` で Python と突き合わせる。
- 対象: 毎回「承認待ちで今の状態が条件に合う人」を全部拾う（取りこぼし防止）。前回の状態との差分（今回新たに支払い済みになった行）は件数として記録する。二重承認・二重メールは、承認の直前に承認待ちを読み直すことと `qa_application_auto_approvals`（user_id が主キー）で防ぐ。承認が失敗した人は次の回にもう一度、メールだけ失敗した人には送り直さない。
- モード: `.env.jarvis_private` の `KAMIOOYA_APPLICATION_AUTO_APPROVE`（`off` / `dry-run` / `on`）。無ければ `dry-run`＝照らして件数を出すだけ（承認もメールもしない）。
- 本番（毎時の回）のモードは **launchd の plist で決まる**（12/27〜。`EnvironmentVariables` の `KAMIOOYA_APPLICATION_AUTO_APPROVE`。`.env.jarvis_private` より優先。install スクリプトの既定は `on`）。`.env.jarvis_private` の値は手で動かす時に効くので、同じ値にそろえる。
- 試し運転に戻すとき: `KAMIOOYA_APPLICATION_AUTO_APPROVE=dry-run sh launchd/install_kamiooya_application_sync_launchd.sh` で入れ直し、`.env.jarvis_private` も `dry-run` にする（`.env.jarvis_private` だけ直しても毎時の回は戻らない）。
- 記録: `sync.log` の各行の後ろに件数（承認待ち・条件に合う・人の確認へ・承認・メール失敗）。名前・メール・番号は出さない。管理画面の申込シートの件数カードに「自動承認 今月・先月・最後の回」と、人の確認へ回った人がいれば注意。自動承認だけ失敗した日は #ops に1日1回。
- 人の確認が要る分の受け渡し（2026-12-31）: 自動承認で片付かない承認待ち（人の確認へ・スイッチ外・シートになし・番号かメールが空）があれば、runner が Orca の中で 002 神大家AI推進のボットへ件数と理由だけを渡す（増えた時と、残ったまま3日ごと。メール・Slack には出さない）。未払いは支払い後に自動承認されるので渡さない。116 メール要対応が承認依頼の自動通知を赤から外した分の受け皿。渡せなかった時は `sync.log` に残し次の回にやり直す。
- 取り込みの間隔: `launchd/install_kamiooya_application_sync_launchd.sh` の既定を毎時 :05 にした（12/21 松野さん「負荷が大きく増えないなら毎時」）。毎時に取り込むのは **2027-01-15 まで**で、1/16 からは runner が毎日1回（0:05 の回。眠っていれば起きた後の最初の回）だけ取り込む＝plist の入れ替えは要らない（期限は runner の `KAMIOOYA_APPLICATION_SYNC_HOURLY_UNTIL`）。入れ替えるまでは今の plist（毎日 0:05）のまま。plist ごと毎日に戻すときは `KAMIOOYA_APPLICATION_SYNC_DAILY=1` で入れ直す。
- **2026-12-21 20:32 有効化済み**（松野さん item 385「有効にしてよい」）: migration 適用・`raimo-auth` v29（main と 25 ファイル一致）・`publish_raimo_1346.py`・launchd 毎時・`KAMIOOYA_APPLICATION_AUTO_APPROVE=on`・`--force` 1回（承認待ち1人・条件に合う0人・承認0人）。GAS は新名称の件名・差出人「神・大家さん倶楽部 事務局」・`received` の道ありを実際の送信履歴と空メールの問い合わせ（送信なし）で確認。`REPLY_TO` は未確認。
- 有効化の手順（記録）: ① migration `20261221_qa_application_auto_approve.sql` を東京に当てる ② `raimo-auth` を deploy・`publish_raimo_1346.py`（管理画面の件数）③ `sh launchd/install_kamiooya_application_sync_launchd.sh`（毎時）④ `.env.jarvis_private` に `KAMIOOYA_APPLICATION_AUTO_APPROVE=on` ⑤ `--force` で1回回して `sync.log` の件数を見る。戻し方は上の「試し運転に戻すとき」。

### 登録人数の推移（2026-12-27 松野さん・アイテム670）
管理者メニュー「ユーザ一覧」の、申込シートの件数の下に出す（管理者だけ・件数だけ・直近30日）。窓口は `GET /admin/registration-stats`、数え方は `lib/registrationStats.ts`。
- 正本は Raimo の `users`。**Supabase の `public.users` は2026年4月で止まった古い写しなので数えない。**
- 有効＝承認済みで、申込シートの退会・滞納で停止していない人（管理者を含む）。全体＝有効＋停止中＋承認待ち。退会・却下した人は入らない。
- 今日はその場で数える。過去の日は `qa_registration_daily`（取り込みのたびに `scripts/kamiooya_registration_daily.py` が今日の行を上書き）。記録を始める前の日は「—」。「新しい登録」だけは登録日から数えるので過去も出る。
- 自動承認＝登録の瞬間（`qa_registration_auto_approvals`。時刻だけ）＋取り込みのたび（`qa_application_auto_approvals`）。
- 2027-01-16 から取り込みは毎日 0:05 の1回なので、その日の行は 0:05 の時点の数になる。
- 反映の順: migration `20261227_qa_registration_daily.sql` → `raimo-auth` の deploy → 画面の公開。

件数だけを読む SQL（毎朝の報告用）:
```sql
select r.day, r.total, r.active, r.pending, r.stopped,
       r.total - lag(r.total) over (order by r.day) as total_diff,
       (select count(*) from public.qa_registration_auto_approvals a
         where (a.approved_at at time zone 'Asia/Tokyo')::date = r.day)
     + (select count(*) from public.qa_application_auto_approvals b
         where b.status in ('approved','mail_failed')
           and (b.approved_at at time zone 'Asia/Tokyo')::date = r.day) as auto_approved,
       r.recorded_at at time zone 'Asia/Tokyo' as recorded_at_jst
from public.qa_registration_daily r
where r.day >= (now() at time zone 'Asia/Tokyo')::date - 7
order by r.day desc;
```

本番反映（松野さんの了承後）:
1. マイグレーション `20261210_qa_application_entries.sql` を東京に当てる（`kamiooya-qa-release.yml` の migration）。
2. Mac で `~/selenium_env/venv/bin/python scripts/kamiooya_application_sync.py` を1回（件数だけ出る）→ `sh launchd/install_kamiooya_application_sync_launchd.sh`。
3. `raimo-auth` を deploy、Raimo の画面・API を `publish_raimo_1346.py`（受付メールの道 `/notify/registration-received` が増える）。
4. GAS（`gas/registration_notify/Code.gs`）を貼り替えて再デプロイ（`type: received` の受付メール）。未反映の間も登録・承認は動き、受付メールだけ出ない。
5. 新規登録をオンに戻すのは運営と決めてから。

## 改善履歴の見せる相手（2026-12-11 松野さん）

「会員の皆さんに見せる改善履歴と、管理者に見せる改善履歴を区分け」。`qa_change_log.audience` で行ごとに分ける。

**改善履歴の文には、会員の名前・連絡先・個人の話を書かない。**

- `members` = 会員全員（既定値。12/11 より前の行はすべてこれ＝見え方は変わらない）、`admins` = 管理者（役割 admin・master_admin）だけ。管理者は両方見え、管理者向けの行には「管理者向け」の小さな印が出る。
- 役割は raimo-auth がサーバーの会員情報から決める（`lib/changeLog.ts` の `changeLogAdminFor`。画面の申告は使わない）。会員には DB の読み出し（`audience=eq.members`）と返事（`publicChangeLog`）の両方で絞る。知らない値は管理者だけに倒す。
- 管理者だけに出している機能の改善は `admins` で載せ、その機能が全員に出た日に `members` へ移す。
- 本番反映: migration `20261211_qa_change_log_audience.sql` → `raimo-auth` の deploy → Raimo の画面（`app.js`）。行の中身の整理（表示から外す・相手を付ける）は別。案は OneDrive P806/6.協議・相談の記録/20261211_改善履歴の整理/。
- トップページ（チャット画面）の上に、改善履歴の最新1件のお知らせ（12/11 松野さん了承）。`/change-log` の先頭1件＝見る人に合う行（会員には会員向けの最新、管理者には両方の最新・管理者向けは【管理者向け】）。30日より前の行・×で閉じた行（端末ごとに記憶）は出さない。押すと改善履歴タブ。画面だけの変更（`app.js`・`index.html`・`style.css`）。

## プロンプト集タブ（2026-12-21 松野さん「運営さんに相談する前に一度具体化して、私だけが見られるような形に」）

並べた文面とコピーボタンだけのタブ。AIナビの中では AI を呼ばない（追加の費用なし。貼る先の AI は会員本人の契約・利用枠）。

- 見える人: スイッチ `prompt_library`（migration `20261221_qa_feature_prompt_library.sql`、`stage='owner'`＝松野さんだけ。owner は `answer_feedback` と同じ）。サーバーは raimo-auth の `GET /prompt-library` が `requireFeature` で止め、見えない人には 404。画面は `/features` にあり、かつ管理者として表示中の時だけタブを出す（`app.js` の `promptLibraryVisible`）。確認用の帯の「会員として見る」・「今の版で見る」ではタブが消える。
- 管理者画面での開き方: 左のメニュー「ユーザメニュー」の「改善履歴」の下にある「プロンプト集（管理者のみ）」。
- 中身の正本: `lib/promptLibraryData.ts`（1本＝8つの欄＋見本「入れた例→出てきた例→確かめた所」）。差し替え・追加はこのファイルを直して `raimo-auth` を deploy するだけ（画面の変更は要らない）。見本・例の物件名・地名・店名・数字は伏せ字（○○・△△・▲▲）。会員の名前・物件・金額・やり取りは書かない（`tests/promptLibrary.test.mjs` がメール・電話・金額・`{変数}`・チャプロ/Raimo の URL の形を見張る）。
- 第1弾の元: エリア調査＝Raimo Biz の Myプロンプト「(一次判断)物件購入エリアの人口動態アドバイス」（チャプロ公開版と同じ本文）。周辺MAP＝同「【周辺MAP作成_Step1.1】基本コンテンツ叩き作成」「【周辺MAP作成_Step1.2】実在検証・評判店リサーチ」。元のプロンプトは変えず、読んで写しただけ（入力欄を［　］に、例の固有名を伏せ字に、チャプロ/Raimo の開き方の案内を「プロンプト集からコピー」に）。募集の文面＝番頭さんの下書き v0.1（松野さんの実物が見つかったら差し替え）。
- 本番反映: migration `20261221_qa_feature_prompt_library.sql` → `raimo-auth` の deploy（`kamiooya-qa-release.yml`）→ Raimo の画面（`publish_raimo_1346.py`）。
- 広げるとき（1月の運営協議の後・別の了承）: 管理者全員は `update public.qa_feature_flags set stage='admins' where feature='prompt_library';`。会員全員は `stage='all'` にし、`app.js` の `promptLibraryVisible` から `App.isStaffAdmin()` を外し、タブの「管理者のみ」の印を消す。戻すときは `'owner'` か `'off'`。

### 長いチャットを軽くする（スイッチ `long_chat_light`、2026-12-25）

- 目的: 長いチャットを開くと Chrome が固まる（会話全体を毎回描き直し、回答ごとに Markdown を変換するため）。
- 中身（画面だけ・`app.js` の `renderChatMessages`）: 10往復を超えたら会話の最後に「新しいチャットをおすすめします」と「新しいチャットを始める」。描くのは最新20往復だけで、前は「以前のやり取りを表示」で出す（チャットを変えると畳み直す）。回答の変換結果は本文ごとに覚えて使い回す（`formatAssistantHtmlCached`、最大300件）。案内とボタンの枠には `data-role` を付けない。スクロール位置は全体の件数で比べる。
- 見える人: migration `20261225_qa_feature_long_chat_light.sql`（`stage='owner'`＝松野さんだけ）。12/25 に `20261225_qa_feature_long_chat_light_reviewer.sql` で `stage='reviewers'`（松野さん＋運営の確認者1人、Raimo の会員 id で指定）。確認者には確認用の帯が出て、「今の版で見る」にすると消える。12/26 に `20261226_qa_feature_long_chat_light_all.sql` で `stage='all'`（会員全員。運営の確認と松野さんの了承の後）。サーバーの変更はない（スイッチ一覧は `featureFlags` がまとめて返す）。
- 本番反映: migration（`kamiooya-qa-release.yml`）→ Raimo の画面（`publish_raimo_1346.py`）。
- 広げるとき（松野さんの画面確認の後）: `update public.qa_feature_flags set stage='all' where feature='long_chat_light';`。戻すときは `'owner'` か `'off'`。
- 注意: 畳んだ古い回答の中への `#reference-` リンクは、「以前のやり取りを表示」を押すまで飛べない。

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private` か GHA Secret。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。

- このフォルダは特定の会（神・大家さん倶楽部）の AI ナビのサーバー側。講座・会員のデータは会の物なので、一緒には渡さない
- Supabase のプロジェクト … 相手の物を作り、`scripts/kamiooya_target.py` の接続先（変数 `KAMIOOYA_PROJECT_REF`）を直す
- 申込シート … 変数 `KAMIOOYA_APPLICATION_SHEET_ID`（ほかの設定と使い方は `scripts/kamiooya_application_sync.py` の先頭。そろっているかは `--check`＝通信なしで見る）と、列の決まり `config/kamiooya_application_status.json`
- 自動承認の入り切り … 変数 `KAMIOOYA_APPLICATION_AUTO_APPROVE`（相手の会の了承を取り直す）
- 管理者・先に試す人 … データベースの `qa_feature_flags` の持ち主
- Dropbox の書き出し先 … `config/kamiooya_navi_dropbox_backup.yaml`
- 回答の文面・会の名前 … `supabase/functions/` の中に残る

## 入れる物の一覧

- Node.js（`npm test` で部品のテスト）
- Supabase（`supabase/migrations/` と Edge Functions。本番への反映は GHA `kamiooya-qa-release.yml`）
- 画面を載せる場所（今は Raimo のミニアプリ。画面の正本は冒頭のフォルダ）
- 答えを作る AI の鍵（変数名は各 Function の中。渡す時に洗い出す＝未確認）
- launchd: `launchd/install_kamiooya_application_sync_launchd.sh`（申込シートの取込）
