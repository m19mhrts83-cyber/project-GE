# Zaim鮮度・二重取込係（613）

複数ツール（Claude Code / Cursor / Codex / GenCode / FlowForge 等）から同じフォルダを開いて使う指示書。  
直した運用知見は**このファイルに追記**する（チャットだけの修正にしない）。

ジャンル: **リソース・家計**（`config/agent_team_genres.yaml`）。Grok リソース経営とは別線（`mixup_kind: none`）。隣係: **612** 年会費ガード／**611** AI枠要約／**316** は財務メトリクス分析（本係は鮮度・費目実行）。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/613](https://jarvis-dashboard-amber.vercel.app/agent-team/613)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_5GzzES3EaIqhlotG9IGGNXjF](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_5GzzES3EaIqhlotG9IGGNXjF)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（開く・閲覧）**: [共有](https://flowforge-259747770348.asia-northeast1.run.app/share/v2D2xrS4Gm9bY0bP)（外部ブラウザOK）
- **FlowForge（編集）**: [flow_5GzzES3EaIqhlotG9IGGNXjF](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_5GzzES3EaIqhlotG9IGGNXjF)（Cursor インブラウザ・**m19m**）
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図: [`flow.md`](./flow.md)
- 運用ルール（Jarvis）: `.cursor/rules/jarvis-zaim-watch.mdc`

## 設計ゲート（4点）

| 柱 | 内容 |
|---|---|
| **入口** | Zaim CSV・`online_accounts`・前回 learn snapshot・学習ルール・`config/zaim_category_catalog.yaml` |
| **確認** | 高確信度の集計／費目は自動適用。曖昧費目・ログインOTPが取れない／失敗した時・「おかしい」suppress 解除だけ人 |
| **履歴** | `/zaim` changelog・学習ルール JSON・Todoist（残留 stale）・本フォルダ `logs/` |
| **停止** | `JARVIS_ZAIM_*_DISABLE`／口座 `automation: off`／Playwright lock 競合／OTP が取れない口座は更新スキップ |

## 1. 役割

- **やること**
  1. **銀行・カード連携の鮮度**: 遅れ（stale）検知 →（Mac）更新ボタン／OTP が取れれば再接続（ログイン OTP は全ボット可） → 再 check
  2. **二重取込・集計の安全な直し**: Watch runner の高確信度アクションを適用
  3. **費目学習（二段）**: 前回CSV×今回CSVの費目変化を累積。**その他系→店名キー**（除外店以外）、**食費など→店+金額キー**。`count>=2` で Web 自動直し。結果を `/zaim` と Slack `#report` に載せる
  4. **開いたときの状態**: 定時サイクル後、ダッシュ冒頭が「遅れなし／学習・修正は確認用」に近づくこと
- **重複外しの自動実行（2026-12-06 松野さん決定）**: weekly（毎日12:00、`launchd/zaim_csv_weekly_runner.sh`）の CSV 取込み成功後に `scripts/jarvis_zaim_dup_exclude.py --apply --yes --types A` を自動で呼ぶ。**型Aのみ・1回5件まで**。型B（同カード・日・額・店で片方だけメモあり）は自動で外さず、候補数をログと報告に出すだけ。失敗しても取込みは失敗にしない。記録は `.jarvis_state/zaim_dup_exclusions.json`（run_id 付き）、戻すのは `--revert-run`。
- **登録の決まり（2026-11-30）**: 証券の増収・減収（評価の値動きメモ）は履歴として残し収支に入れない。誰が登録しても必ず「集計に含めない（常に含めない）」を選び、再読み込みで確認する（確認できなければ成功扱いにせず `#ops`）。登録は `zaim_money_create.py`（区分に増収・減収があれば自動で除外・終了コード4＝登録済みで未確認＝再登録しない）、やり直し・戻すは `zaim_exclude_after_create.py`。手入力の漏れは Watch の `must_exclude` が拾う
- **やらないこと**
  - 対外送信・秘密の再掲・勝手な Todoist close
  - Suica 画像認証・ANA／NRK 等の対象外口座の無理押し
  - 学習1回だけの断定適用（原則 `count>=2`。閾値変更は別チャットで合意してから）
  - 除外店（Amazon／アオキ等）への**店名キー**自動直し（物によって費目が違う）
  - 年会費ガード本体（**612**）・AI枠頻度提案（**611**）・夜間メトリクス分析の本線（**316**）

## 2. 動き出す合図

- [x] **時間（本線・朝）**: 火・金 **09:00** JST — bank check ＋（設定時）stale 更新 ＋ Watch（`--skip-finance`）
- [x] **時間（本線・昼）**: 毎日 **12:00** JST（2026-12-06 松野さん決定） — **PayPayカードの連携更新（1日1回・§6 A-2）** → CSV 取込 → learn → Watch → snapshot
- [x] **時間（自動取得非対応の口座）**: 火・金 **09:00** JST — Orca 定時の事前チェックが更新を押す（§6 A-2）
- [x] **時間／CI**: GHA `zaim-finance-sync` — check と Watch（**更新ボタンは押さない**）
- [x] **人が頼む（副）**: 「Zaim 見て」「再接続して」「費目直して」等 → runner／reconnect
- [x] **ダッシュキュー**: `/zaim`「今すぐ更新」→ Mac `refresh_queue` poll
- [ ] 毎日朝オープン取りこぼし強化（合意後に本線化）
- [x] **時間（見張り・運用 2026-12-21〜）**: 毎日 **13:00** JST（12:00 の取込の後）— Orca 定時。**事前チェックつき**（`scripts/precheck_zaim_613.py`）で、**知らせるのは変化があった時だけ**。報告先は **#ops**。手順は §6b-2

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | 鮮度・学習件数の要約、`#ops` 文面 |
| 外部連携（API） | ○ | Supabase `watch_status`（`zaim_quality`）投影 |
| CLI | ○ | `jarvis_zaim_*` 一式（下記） |
| ブラウザ／Playwright | ○ | Mac 専有。CSV export・銀行更新ボタン。GHA は check のみ |
| 画面操作（OTP） | △ | ログイン OTP は全ボット可。Messages DB／メール OTP。値はチャットに出さない |

**秘密**: `.env.jarvis_private` のみ。本フォルダ `.env` はキー名だけ（[`.env.example`](./.env.example)）。  
**人が確かめる**: `/zaim` の「確認した」「おかしい」、曖昧費目のピッカー、ログイン OTP が取れない口座の手動更新。

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 定時・健全性 | Slack `#ops`（失敗・残留 stale・学習衝突があるとき。ゼロ報告は連投しない） |
| 費目直し・学習の確認 | Slack `#report`（自動直し or 新規学習が1件以上のときだけ。直った前提で中身を確認用） |
| 要判断 | Slack `#consult`（費目方針・閾値変更・口座 automation 変更） |
| 人が見る画面 | Jarvis `/zaim`（ピン・学習一覧） |
| Webhook | env キー名のみ: `SLACK_WEBHOOK_AI_TEAM_REPORT` / `OPS` 系 |
| 報告オフ | `JARVIS_ZAIM_CATEGORY_SLACK_REPORT_DISABLE=1` |

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | 大佐に依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

## 5. 成果物の置き場

| 種類 | 場所 |
|---|---|
| 人が見る入口 | https://jarvis-dashboard-amber.vercel.app/zaim （ローカルは `/zaim`） |
| Watch／changelog | Supabase `jarvis-dashboard` の `watch_status`（id=`zaim_quality`） |
| 学習ルール・snapshot | `~/git-repos/.jarvis_state/`（`zaim_learn*` 等。値・中身をチャットに貼らない） |
| 口座設定 | `config/zaim_bank_sync_watch.yaml` / `config/zaim_quality_watch.yaml` / `config/zaim_category_catalog.yaml` |
| Mac ログ | `~/Library/Logs/jarvis_zaim/` |
| このフォルダ | `logs/`（サイクル結果の短い MD。秘密なし） |

## 6. 作業手順（一本の流れ）

外部ツール（launchd／GHA）と AI は**別線にしない**。実装手段が違うだけの**分岐→合流**。最終の人向け出口は常に **`/zaim`**（＋必要時 `#ops`）。

### A. 火・金 09:00（鮮度）

0. `jarvis_zaim_online_accounts.py --fetch`（**読み取り専用**。Zaim 連携設定ページの各口座「最終更新」とエラー表示を1回だけ読む。押す操作なし。取れなければ前回分を残す。結果は `.jarvis_state/zaim_online_accounts.json`）
1. `jarvis_zaim_bank_sync_check.py`（遅れ・欠落の数値化）。判定の軸は2つ:
   - CSV の最終取引日のラグ（従来）
   - Zaim の更新日時・エラー表示（2026-11-25〜）。**更新日時が閾値内でエラーなし → 取引が古くても stale にせず「取引なし・連携OK」（`sync_state: alive_no_txn`）**。更新日時が古い（`sync_stopped`）／エラー表示（`needs_reauth`・`sync_error`）→ stale。更新日時が取れない・口座が画面で見つからない（`unverified`）→ 従来の CSV 判定に戻し「更新日時は確かめられなかった」と表示（安全側）
2. 許可時: `jarvis_zaim_bank_sync_manual.py --from-stale`（または `jarvis_zaim_reconnect.py --from-stale`）。ログイン OTP は YAML `otp_channel` がある口座のみ。**コードの取得はログイン専用の `jarvis_login_otp.py`（2026-12-06 アイテム321 P0）**：「更新」を押した後に届いた物だけ・差出人（具体名）一致必須・振込/送金の語は除外・桁数固定。入力欄とボタンは YAML の `otp_input_selector`／`otp_submit_selector`／`otp_submit_text` にある物だけ（無ければ人へ）。`--try-otp` は最初に chat.db（フルディスクアクセス）を確かめ、読めない SMS 口座は始めない。試行は再ログイン台帳（1サイト1日2回・22〜7時なし・停止中は試さない）と監査ログ（`.jarvis_state/relogin_audit.jsonl`、値なし）に残る。送金アシストの `jarvis_transfer_otp.fetch_otp` は再ログインでは使わない
   - **パスワードの保存（2026-12-06 アイテム321 P1）**：`jarvis_credential_store.py` の `exists／read／save_next／promote` が唯一の入口。保存先は `JARVIS_CRED_BACKEND`（`1password`＝エージェント保管庫・書込み鍵 jarvis-agents-rw／`keychain`＝暫定）。項目は `relogin_<サイト>`（セキュアノート）、欄は `password_current／_next／_previous`。変えたら `#ai-hub` に項目と時刻だけ一報（値なし）。消さない（空にするだけ）。旧キーチェーンからの一度きりの移行は `jarvis_credential_migrate.py`（既定は計画だけ・`--apply` で実行・移し先に違う値があれば上書きしない）
   - **人に頼む口（2026-12-07 アイテム321 P2）**：人が要る結果（コードを自動で取れない・分からない画面）は、手続きを始めず依頼の行（Supabase `relogin_requests`）にして待つ。知らせは `#ai-hub` に 7:00〜22:00 だけ（夜の分は朝）・定型・［今やる］［あとで］［このサイトは手動］の署名つきリンク（窓口 `relogin`・環境変数 `RELOGIN_ACTION_TOKEN`・12時間）。押されなければ朝 7 時・夕 19 時のまとめに 1 行だけ。押された依頼だけ `jarvis_relogin_listener.py`（launchd 1分・`launchd/install_relogin_listener_launchd.sh yes` で登録）が Mac で始め、入力ページの値を 1 回だけ受けて入れる（受けるのはログインのコードと画像文字だけ・読んだら消す・時間切れは何も送らず閉じる）
   - **画像文字（2026-12-07 アイテム321 P3）**：文字入力型だけ。`jarvis_captcha.py` が画像文字の要素だけを切り抜き（ページ全体は撮らない）、`--try-captcha-ai`（または `JARVIS_CAPTCHA_AI=1`）の時だけ AI が **1 回**読む（`JARVIS_CAPTCHA_AI_CMD`＝既定は `jarvis_captcha_ai_reader.py`・Claude Code の定額枠・画像だけ渡す・従量課金 API なし）。答えは英数字3〜12文字の形でなければ捨てる。外れた・AI 未許可・設定なしは人へ（入力ページで画像を見て入れる＝依頼の kind `captcha`）。YAML は口座ごとに `captcha_type: text`・`captcha_image_selector`・`captcha_input_selector`・`captcha_submit_selector|captcha_submit_text`（無ければ押さない）。`captcha_type` が text 以外（パズル型・チェック型）は最初から人（kind `decision`）
   - **金融機関の公式サイト（L3・2026-12-07 アイテム321 P4）**：設定は `config/relogin_sites.yaml`（型だけ・公開）＋ `.jarvis_state/relogin_sites.private.json`（実 URL・セレクタ・非公開。見本 `.jarvis_state/relogin_sites.private.example.json`）。してよい操作は login_check／password_change（強制された時だけ）／logout／consent_renew（Zaim 連携の同意の更新・読み取りだけ。2026-12-31 アイテム822・A-6）の 4 つ。許可ホスト以外・振込/送金などのパスは開く前に遮断。設定が足りないサイトは動かない。手順は 1 サイトずつ `scripts/jarvis_relogin_site_run.py --site <id> --dry-run` → 通れば `--live-once --yes`（設定を変えたら dry-run からやり直し・同じ設定での本番は 1 回だけ）。パスワードが違うと言われたら即停止（打ち直し 0 回）・ロック/見たことのない画面は押さずに停止して自動を止める。強制変更は「次を保存→読み戻し→変更→新しい方で確認→昇格」で、結果が不明なら今と次を両方残して止まる。保存先の既定は 1Password（エージェント保管庫）。618 の取得器の共通部品化は後段（Orca で動かすかの判断待ち）
3. `jarvis_zaim_watch_runner.py --skip-finance`（二重取込・費目の安全適用）
4. 残留 stale／失敗があれば Todoist または `#ops`（dedupe あり）

**ログインの扱い（2026-12-26）**: Zaim のログイン Cookie は約2時間で切れるので、定時の最初は切れているのが普通。`jarvis_zaim_online_accounts.py --fetch` と `jarvis_zaim_bank_sync_manual.py`（`--from-stale`・`--manual-only`）は CSV 取込みと同じ開き方（`zaim_budget_apply.open_browser_context`）を使い、ログイン画面なら **1回だけ**入り直す。素の headless Chromium は使わない（403 で弾かれる）。403・画像認証は繰り返さず失敗で終わる（fetch は `last_failed` に理由・前回分を残す／manual は終了コード 2）。

**ネット未接続・短い起床の時（2026-12-29）**: ふた閉じの短い起床（DarkWake）では 09:00 の回がネット未接続で走ることがある。runner は `pmset -g systemstate` で短い起床でなく、かつネットにつながるまで、**同じ回の中で**待つ（30秒ごと。眠っている間は止まり、起きたら続き）。日をまたぐか12時間を過ぎたら何もせず「ネット未接続で見送り」を `bank_sync.out.log` に書いて次の火・金の回に任せる。待っている間に Mac を再起動すると、その回は無くなる。ロック解除の回収（`jarvis_screen_unlock_catchup.py`）には頼らない（解除の通知を受け取れていないため）。

### A-2. 追加の質問（確認コード）の自動入力（2026-12-31・松野さんの依頼）

Zaim が PayPayカードの更新中に「追加の質問（確認コード）」を出した時だけ、Mac の iMessage に届いたコードを1回入れる。部品は `scripts/jarvis_zaim_question_otp.py`、画面の流れは `jarvis_zaim_bank_sync_manual.py`。

- **対象**: `config/zaim_bank_sync_watch.yaml` の `question_auto`（許可リスト）だけ。入れるのは PayPayカードのみ（Vポイントサイトは見るだけ・下の段4）。銀行の IB・送金・618 の取得器では使わない
- **いつ押すか**: 1日1回だけ（再ログイン台帳 `paypay_card` で数える。22〜7時は押さない）。火・金は 09:00 の Orca 定時（`~/.local/bin/zaim-manual-only-precheck` → `--manual-only`）、ほかの日は 12:00 の CSV 取込みの前。最終更新が今日または6時間以内・更新中なら押さない（人や Zaim が更新した直後）。質問がすでに開いている時も押さない（人が答えている途中かもしれない）。`--from-stale` はこの口座を押さない
- **読む通知**: chat.db を読み取り専用で開き、押した時刻から5分以内・受信だけ・許可した送り主だけを SQL で絞る。本文の型（`@login.yahoo.co.jp #コード` まで全文一致）に合う一番新しい1通。小窓を開いてから最長90秒待つ
- **入れる条件**: 小窓の見出しが口座のサービス名と同じ・質問文が合う・欄が1つ・［送信］が1つ。パスワード欄（ログイン情報の小窓）・画像認証・別の質問なら何も入れない。送信は同じ回で1回だけ。2度目の質問は人へ
- **人へ回る時**: 結果が `needs_human`（終了コード 3）。`question` に理由の語（`no_code`・`login_form`・`other_question` など）だけが出る
- **残さない物**: コード・本文・送り主は、ログ・例外・監査・画面の写しのどれにも出さない。残るのは見つかったか・送ったかと時刻だけ（`.jarvis_state/relogin_audit.jsonl` の `zaim_question`、12:00 の回は `~/Library/Logs/jarvis_zaim/question_update.log`）
- **送り主の設定**: `.env.jarvis_private` の `ZAIM_QUESTION_SENDERS_PAYPAY_CARD`（1か所だけ・値はリポに書かない）。無ければこの機能は働かず、今までどおり人へ回る。番号が変わったら、ここだけ直す
- **止める**: `JARVIS_ZAIM_QUESTION_DISABLE=1`

**段4（2026-12-31・アイテム822・松野さんの答え D5）**: 許可リストを広げるための2つ。
- **1口座ずつ処理**: 許可リストの口座は、他の口座と混ぜず「押す→更新されるか人へ回るまで見届ける→次の口座」の順。押した時刻は口座ごと（前の口座が終わった後）。同じ送り主から複数の口座にコードが届いても、前の口座の物を後の口座に入れない。`read_code` は使った通知の行番号（値ではない・ログに出さない）を返し、同じ実行の中で二度使わない。持ち時間は `--wait-sec` を残りの組で分ける
- **`mode: observe`（見るだけ）**: 質問が出た時、小窓を開いて形と通知の型を確かめるだけで、**何も入れずに閉じる**（その回は人へ回る・終了コード 3・結果の `question` は `observed`）。残すのは真偽6つだけ（`relogin_audit.jsonl` の `zaim_question_observe`: 見出し `heading_match`・質問文 `question_match`・欄が1つ `one_field`・送信が1つ `one_submit`・許可した送り主から時間内に届いた `code_arrived`・本文が型に全文一致 `body_match`。bool 以外は書けない）。コード・本文・送り主は残さない
- **Vポイントサイト**: `question_auto` に `v_point` を `mode: observe` で足した（質問文・本文の型は PayPayカードと同じ物を「期待」に置いてある・【未確認】）。押すのは火・金だけ（`press_weekdays: [1, 4]`・1日1回・夜なし）。送り主は `.env.jarvis_private` の `ZAIM_QUESTION_SENDERS_V_POINT`（松野さんが1回確かめて置く。**無い間はこの口座は働かない**）。6つが全部真の観察が1回取れて、型が PayPayカードと同じなら、`mode: active` に替える別の PR（それまで入れない）。違った時は、その型をこの口座の `question_text`・`body_pattern` に直して、もう一度 observe から
- **Vポイントサイトの送り主を観察の回で覚える**（2026-12-31 大佐了承）: `v_point` に `learn_sender: true`。`ZAIM_QUESTION_SENDERS_V_POINT` がまだ空の間だけ、観察の回（火・金）で小窓の形が全部合い、決めた時間内（`code_wait_sec`）に届いた確認コードSMS（PayPayカードの送り主は数えない）が**ちょうど1通**の時に限り、その送り主を `.env.jarvis_private` のその1行に追記する（置く前に `.env.jarvis_private.bak-日付-sender` へバックアップ・すでに値があれば触らない・ほかの行は変えない）。0通・2通以上・形が合わない時は置かず、監査（`zaim_question_observe`）に `sms_count`（通数）・`sender_learn`（saved／count_0／count_2plus／form_not_ok／already_set／write_failed）・`sender_saved` だけ残す。本文・コード・送り主は残さない。置いたあとも `mode: observe` のまま何も入れずに閉じる（active は別の PR）。置いた次の回から、普通の見るだけ（許可した送り主から届いたか・型に全文一致か）になる
- **Vポイントサイトの `--from-stale`**: 許可リストに入ったので、他の口座と同じく `--from-stale` は押さなくなった（Zaim の自動更新に任せる。火・金の観察の回だけ押す）
- **残高の取れた時刻（段5・2026-12-31）**: `jarvis_liquidity_weekly.py` が連携設定ページの最終更新を `liquidity_snapshots.source_fetched_at` に残す（`liquidity_accounts.watch_id` → 名簿の `online_match` → 画面の行がちょうど1つの時だけ。決まらなければ時刻不明）。連携が止まっている口座は時刻が進まず新しい行が増えないので、残高は「古い」と画面に出る（`stale_after_hours` 既定72時間）。書き方の決まり・読む側の見せ方は 618 の CLAUDE.md。新しい列・view `liquidity_latest` は migration `20270109_liquidity_source_fetched_at.sql`（適用は了承後）で、無い間は従来どおり。
- **残高の照合で「未確定」を黙って捨てない**（2026-12-31 大佐了承）: `jarvis_liquidity_weekly.py` の照合は、照合語に当たる口座が画面に無い（`no_match`）・当たった口座の名前が同じ画面に2件以上ある（`duplicate_name`。切り詰められた名前が重なった場合で、残高の大きい方は取らない）を、これまでの `multiple_candidates`・`already_used` と同じく `unresolved`（口座IDと件数だけ）に積み、その口座は残高を書かない。書き込みの決まりは変えない。名簿 SQL を了承する時は `kind` と `count_in_assets` を必ず見る。
- **カードを名簿に足す時は `count_in_assets=false`**（2026-12-31）: カードの負の残高が家計B/Sの「資産・現金」に入って合計を下げるため。
- **同意し直しの直後は、古い写しで止まり扱いにしない**（2026-12-31 大佐了承）: 同意の台帳に本人（owner）か bot が記録した同意日があり、それが画面の写し（`zaim_online_accounts.json`）の取得日と同じ日かそれより後で、判定が「更新日時が閾値より古い（sync_stopped）」だけの口座は、`sync_state=after_consent`（止まりに数えない・Todoist 起票・`--from-stale` の対象にしない）にして、次の写しで判定する。再ログイン要・連携不可・エラーの表示（needs_reauth・sync_error）は同意日があっても従来どおり止まり。同意日のあとに取った写しがまだ古ければ、普通に止まり。台帳が読めなければ従来の判定。結果 JSON の `after_consent`（口座 id の一覧）と要約「同意し直し後の写し待ち N件」に出る。

### A-3. Zaim 連携の「成功」と「残り」を見える形に（2026-12-31・アイテム822 の段1・読むだけ）

「成功した口座と、何をして成功したか／残り」を `/kpi/all#zaim-detail` に出す。段1は**記録と表だけ**で、同意の台帳・同意の自動更新・確認コードの拡張・残高の「取れた時刻」は入れていない（段3以降。先回りは A-4。本人の了承待ちの物は了承が出るまで入れない）。口座名・人名・金額・値は、記録にも表にも入れない（口座は名簿の id か、名前の短いハッシュ）。

- **行動の記録**: `scripts/jarvis_zaim_link_log.py`。更新を押した・確認コードを入れた・再接続した結果を、`.jarvis_state/zaim_link_actions.jsonl` に1行ずつ足す（at・key・action・trigger・result・run_id だけ。値なし）。`jarvis_zaim_bank_sync_manual.py` の3つの出口（`--manual-only`／`--question-only` の押した口座・確認コード・`--from-stale`／`--names`）と `jarvis_zaim_reconnect.py` から呼ぶ。書けなくても本線は止めない。件数だけ見る: `python3 scripts/jarvis_zaim_link_log.py --status`
- **口座×日の記録**: Supabase `zaim_link_daily`（migration `apps/jarvis-dashboard/supabase/migrations/20270105_zaim_link_daily.sql`。**適用は大佐の了承後**。画面は名簿の人が読むだけ・書くのは Mac の service_role）。毎日 12:00 の `jarvis_zaim_link_kpi.py --push` が同じ日の行を上書きする。その日の連携設定ページの写しが今日の物でない日は `unverified`（正常とも止まりとも数えない）。表が無い間は、過去分を「読めない」として新しい物差しを「測れない」と出し、今の KPI だけを送る
- **12:00 の回の写し**: runner が、写しが今日の物でなければ `jarvis_zaim_online_accounts.py --fetch --headless` を1回だけ（読むだけ・押さない・共有ロックの前）。火・金 09:00 や `--question-only` で今日の写しが取れていれば画面は開かない。止める: `JARVIS_ZAIM_SNAPSHOT_DAILY_DISABLE=1`。ログ: `~/Library/Logs/jarvis_zaim/snapshot_daily.log`
- **KPI の追加項目**: 口座の行に `key`・`method`・`how`・`consent`・`blocked_by`・`stopped_since`・`turn`。`kpi` に `hands_free_ratio`・`hands_free_n`・`observed_days`・`consent_due`・`consent_due_human`・`consent_unknown`・`mttr_days`・`self_fixable_stopped`。`metrics` に `kpi_zaim_hands_free_ratio`（記録が30日に満たない間は送らない）。今の「正常な口座の割合」の定義・分母・目標は**変えていない**。同意の期限（`consent_*`）は同意の台帳（段3）が入るまで「未計測」
- **銀行側の停止**: `.jarvis_state/zaim_link_decisions.private.json` に `{"decisions": {"口座名の一部": {"kind": "external", "until": "YYYY-MM-DD", "note": "…"}}}`。期限つきだけ読み、期限を過ぎたら自動で外れる。止まりのまま数え（割合は動かさない）、「自分たちで直せる止まり」からは外す
- **人の手なしの数え方**: 今の分母のうち、今日 ok で、直近30日に止まりの日（銀行側の停止の日を除く）も人の行動も無く、「手動で続ける」でない口座。30日のうち写しの無い日が6日以上の口座は「判定できない」。誰が直したかは、ボットの成功の記録があれば bot（見た）、無ければ原因の型から human／zaim_auto（**推定**と表示）
- **テスト（ネット・ブラウザ・本番の表に出ない）**: `python3 -m unittest scripts/tests/test_zaim_link_kpi.py scripts/tests/test_zaim_link_log.py scripts/tests/test_zaim_reconnect_log.py scripts/tests/test_jarvis_zaim_bank_sync_manual.py scripts/tests/test_zaim_csv_daily_schedule.py`、画面側は `cd apps/jarvis-dashboard && node --experimental-strip-types --test tests/kpi.test.mjs`

### A-4. 先回りの更新（2026-12-31・アイテム822 の段2・松野さんの答え D4）

同意の期限（口座R1〜R3は許可が7日）が切れる前に、API 銀行の「連携データを更新」を毎日の回で押す。今までの「10〜21日止まってから押す」（`--from-stale`）は安全網として残す。**公開の名簿の `keepalive.enabled` は `false` のまま。有効にしているのは非公開の上書き側だけ（2026-12-31 に口座M2の1件で1回確かめ、最終更新が進んだので、同日 大佐の了承で `only_ids` を空にして R1〜R3 以外の全口座に広げた。実際に押すのは翌日12:00の回から）。**

- **対象（12口座）**: `config/zaim_bank_sync_watch.yaml` の `keepalive_days: 3` がある口座。口座R1〜R3・PayPay銀行・三井住友 刈谷・三菱UFJ 2口（`mufg_ap`・口座M2）・滋賀・東海労金・大垣共立・名古屋・SBJ（口座J）。京都（更新ボタンが無い）・住信SBI 2口（銀行側の停止中）・カード・ポイント類は付けない。`link_method`（api／idpw／none）は全口座に書いてある（KPI の「方式」に使う）
- **押す条件（全部。`select_keepalive`・画面を開かずにテストできる純粋な関数）**: 写しの行がちょうど1つ／更新中でない／定期更新のみ・自動取得非対応でない／注意文・連携不可の表示なし／最終更新が3日以上前／冷却（20時間・`--from-stale` と同じ名前で共有）の外／再ログイン台帳が可（**1口座1日1回・22〜7時なし**・停止中でない・読める）／`question_auto` の口座でない。外れた口座は理由の語（`fresh`・`notice`・`cooldown`・`night`・`daily_limit`・`stopped`・`row_not_single`・`over_limit` など）で `--list` と結果の `keepalive.held` に出る。1回の実行は古い順に**6件まで**
- **いつ**: 毎日 12:00 の CSV runner の `--question-only --keepalive --headless --lock-wait 120 --wait-sec 420`。無効の日は画面も開かない。火・金 09:00 の `--from-stale` は残る（冷却を共有するので同じ口座を同じ日に二度押さない）
- **押し方**: 押す直前に再ログイン台帳へ1回数える（途中で落ちても同じ日に押し直さない）。成功は「最終更新が押した時刻より後になった」時だけ（押せたことを成功にしない）。口座名の一致は完全一致。結果・ログ・行動の記録（`trigger: keepalive`）は **id だけ**で、口座名は出さない
- **止まる**: 同じ口座が3日続けて進まない（pending・メニューが決まらない）→ 再ログイン台帳 `stop`＋依頼の行（kind `unknown_screen`）。人が解くまで押さない。注意文が出た口座は押さず（`notice`）、同意の更新（段6）の持ち場。止めスイッチ: `JARVIS_ZAIM_KEEPALIVE_DISABLE=1`／YAML か非公開の上書きの `keepalive.enabled`
- **有効にする順（大佐の了承ごと）**: ①規約を読む（済み・下） → ②`--keepalive --list`（押さない）で対象を目で見る → ③`only_ids` で**最初の1口座は口座R1〜R3以外（同意が生きている API 銀行）から選び**、1口座で1回だけ有効にして最終更新が進むか確かめる → ④問題なければ `only_ids` を空にして全部（口座R1〜R3は下の印で外れたまま）。有効化は大佐の指示後。②の確かめ方: `$PY scripts/jarvis_zaim_bank_sync_manual.py --keepalive --list --headless --lock-wait 120`（Zaim の連携設定ページを読むだけ。銀行のサイトは開かない。出力は id と理由だけ）
- **Zaim の利用規約（2026-12-31 に読んだ結果）**: `https://kufu.jp/terms/zaim`（改定 2025/10/27）。プログラム・ボット・自動化を名指しで禁じる条は無い。ただし第15条第1項第5号「通常に本サービスを利用する行為を超えてサーバーに負荷をかける行為」が、機械的な更新の頻度によっては問われうる。規約だけでは「当たる／当たらない」を決められない。そのため1口座1日1回・3日より古い時だけ・1回6件まで・夜なし・止めスイッチつきにしてある。**禁止と読む材料は見つかっていない**が、判断は大佐
- **口座R1〜R3は同意し直すまで外す（2026-12-31 大佐）**: 22日止まりで許可が切れている見込み。非公開の上書きの `"hold": {"bank_r1": "pending_reconsent", …}`（id 指定・理由の語）を付けた口座は、先回りで押さず（理由 `pending_reconsent`）、止まりの判定・知らせ（`zaim_bank_sync.json` の stale・Todoist の知らせ）にも出さない（`reconsent_wait` に控える。画面の KPI は止まりのまま数える）。印は公開の名簿には書かない。復帰（印を外す）は大佐の指示で、松野さんが同意し直した後
- **口座R1〜R3（許可が7日の型）の確かめ方（同意し直した後）**: 「更新を押すと7日の許可が延びる」は規定からの推測。松野さんが3口座を1回同意し直す → 先回りを有効に → 14日間、同意し直しなしで最終更新が進み続ければ成立（8日目を越えた時点で一次判定）。2回続けて切れたら、この3口座の先回りを止めて松野さんへ選択肢（同意の自動更新に回す／Zaim から外す／そのまま）
- **名簿の人名**: 口座R1〜R3・口座J・口座M2 は YAML に `id`＋一般的な `label`＋`private_only: true` だけ。画面上の名前（`online_match`）・CSV の名前（`match`）・表示名（`label`）は `.jarvis_state/zaim_bank_sync_watch.private.json` の `online_match`／`match`／`label`（口座 id → 値）に置く。この上書きが読めない環境（GHA）では `private_only` の口座を判定から外す（「未検出」を出さない）。上書きの `keepalive`（`enabled`・`only_ids`）で、PR なしに有効・無効を切り替えられる
- **テスト**: `python3 -m unittest scripts/tests/test_zaim_keepalive.py scripts/tests/test_jarvis_zaim_bank_sync_manual.py scripts/tests/test_zaim_csv_daily_schedule.py scripts/tests/test_zaim_question_otp.py scripts/tests/test_zaim_bank_sync_online.py`

### A-5. 同意の台帳と知らせ（2026-12-31・アイテム822 の段3・松野さんの答え D8・読むだけ）

API 銀行の同意の期限を口座ごとに持ち、期限の前に人へ知らせ、切れたらすぐ知らせる。**銀行のサイトも、Zaim の「連携データを更新」も触らない**（同意の自動更新は A-6。枠組みだけ入っていて、銀行ごとに有効にするまで動かない）。口座は名簿の `id` で持ち、口座名・番号・金額・人名は台帳にもログにも書かない。

- **台帳**: `.jarvis_state/zaim_consent_ledger.private.json`（`JARVIS_ZAIM_CONSENT_LEDGER` で差し替え・公開リポに入れない・読めない時は作り直さず止める）。初期値は非公開の `.jarvis_state/zaim_consent_seed.private.json`（`JARVIS_ZAIM_CONSENT_SEED`）から1回だけ。対象は名簿の `link_method: api`（`consent_track: false` の口座＝銀行側の停止中の住信SBI 2口は除く）
- **期限の決め方（推測で延ばさない）**: ①画面・規約で確かめた期限（基準「画面で確認」「規定」）→ ②延長型（口座R1〜R3）は「最後の更新成功＋7日」→ ③非延長型は「最終同意日＋日数」。日数が分からなければ **90日を仮に置き、基準を「推定」と明記**（観測した寿命があれば短い方）→ ④最終同意日が分からなければ**「未確認」**（期限を作らない）。最終同意日は、切れを観測したあと更新が通った日（誰がしたかは行動の記録に `consent_renew` の成功があれば bot、無ければ不明）か、松野さんが済んだと伝えた日（`--mark-owner`）
- **次の更新は誰か（`renew_mode`）**: `human`（人）→ `observe`（見るだけ）→ `armed_once`（1回だけ）→ `auto`。止める `stopped` はどこからでも。進める順はコードで固定（`--set-mode`）。今は全口座 `human`。`auto` は、「1回だけ本番」の同意を `--update` が確かめた時に上がる（A-6。人が `--set-mode` で `auto` にしても、確かめた記録と設定のハッシュが合わない間は動かない）。プログラムが止まった時は `stopped`（理由の語つき）になり、人が `human` に戻す所からやり直す
- **知らせ（D8）**: ①**止まった時**はすぐ #ai-hub に1行（`--update` の中。夜22〜7時は出さない・同じ止まりでは1回・同意し直し待ちの印がある口座は出さない）②**正常に更新した時**（bot が同意を更新・延長型の残り2日以下・手動の銀行が期限14日以内）は朝(7時以降の最初の再ログイン listener の周)に1通にまとめて1回だけ（Slack に届いたと確かめられた時だけ「出した」と記録・同意し直し待ちの印がある口座は出さない）③**手動の銀行**は期限の14日前に Todoist へ1件起票（期日は期限の7日前・口座の呼び名・期限・基準・店番号や1Password の項目名のような手がかりだけで、口座番号・ID・パスワードは書かない）。**重複起票しない・閉じない・コメントまで**（復旧を確認したら「同意の更新を確認。最終更新 ◯/◯」と1回コメント。同じ期間で期限の見込みだけ変わったら新しい起票でなくコメント）。起票に失敗したら記録せず次の回にやり直す
- **KPI**: `jarvis_zaim_link_kpi.py` が台帳を読み、口座の行の `consent`（期限・残り日数・基準・次は誰）と `consent_due`／`consent_due_human`／`consent_unknown` を埋める。台帳が読めない・空の時は「測っていない」（0件と書かない）
- **いつ**: 毎日 12:00 の CSV runner の中、写しの読み直しの後に `jarvis_zaim_consent_ledger.py --update --seed --notify`（読むだけ・失敗しても続ける・止める: `JARVIS_ZAIM_CONSENT_DISABLE=1`）。朝の1通は `jarvis_relogin_listener.py` の周
- **テスト**: `python3 -m unittest scripts/tests/test_zaim_consent_ledger.py scripts/tests/test_zaim_link_kpi.py scripts/tests/test_zaim_csv_daily_schedule.py`（架空の口座・日付だけ。Todoist・Slack は実際には呼ばない）

### A-6. 同意の自動更新の枠組み（2027-01-01・アイテム822 の段6a・**まだどの銀行でも動かない**）

同意の期限が切れた銀行について、定時のプログラムが番号とパスワードを入れ、**読み取りだけと確かめた時だけ**同意を押すための枠組み（松野さんの答え 2026-12-31: パスワードはボットに任せる・読み取りだけの同意はボットが押してよい）。段6a で入れたのは、対象選び・手順と止まる条件・同意ページの確かめ・台帳への記録・dry-run とテストだけ。**銀行のページを開く実装（ブラウザを動かす側）・本番の引数・launchd への配線・実際の設定は入っていない**（銀行ごとの有効化＝段6b）。

- **場所**: `scripts/jarvis_zaim_consent_renew.py`（Z09 `select_targets`・Z10 `renew_one`・`check_consent_page`・`dry_run`）。操作は `jarvis_relogin_sites.ALLOWED_OPS` の4つ目 `consent_renew`。設定は `config/relogin_sites.yaml` の `consent:`（公開は型の説明だけ・中身は非公開の上書き）
- **AI は銀行のサイトを開かない**。動かしてよいのは `--dry-run` だけ（何も開かない・何も押さない・値を取り出さない。本番の引数は無い）。見るだけ・1回だけ本番・定時は、段6b で launchd の定時の中だけに足す
- **試してよい条件（全部・1つでも外れたら動かない。理由の語を返す）**: ①方針の記録 `.jarvis_state/zaim_auto_policy.private.json` に、全体の答え（`zaim-q1`・`zaim-q3`）と、その口座の「パスワードの写しの了承」（`kind: password_copy` で **`account` が名簿の口座 id と同じ**。了承は口座ごとで、`site` だけの記録・別の口座の記録は適用しない＝同じサイトの別の口座は隣の口座の了承で通らない。`site` も書いた記録はサイト id も同じ時だけ。記録日の新しい物だけを見る＝取消が勝つ）が、採用済み・次回基準・期限内である（**読めない時は「了承なし」ではなく「読めない」で止まる**。適用した decision_id は結果に残す）②エージェント保管庫に要る欄が全部ある（有無だけ見る）③設定がそろい dry-run が通っている（設定のハッシュが一致。変えたら dry-run からやり直し）④同意の台帳の `renew_mode` が `observe`／`armed_once`／`auto`、かつ**切れを観測している**（期限の前に同意し直すことはしない）⑤再ログイン台帳が可（その銀行で1日1回・22〜7時なし・停止中でない・読める）⑥確認コードが要る銀行は、届く道（SMS・メール）が使える（銀行アプリの中のコードの銀行は対象外）⑦止めスイッチ `JARVIS_ZAIM_CONSENT_RENEW_DISABLE=1`／全体停止 `JARVIS_RELOGIN_DISABLE=1`／`DEBUG=pw:*` が無い。加えて、1つの止まりにつき押すのは1回・`armed_once` は1回使ったら人が改めて `armed_once` にするまで動かない・`auto` は確かめた時と設定のハッシュが同じ時だけ
- **同意ページの確かめ（押す前・3つ全部）**: 権限の項目が、その銀行の「読み取りの許可リスト」に全部入っている（空白と全角半角の違いは無視・完全一致）／権限の欄に 振込・送金・振替・出金・支払・登録の変更・購入・売却・売買・注文・申込 などの語が無い（サイトの設定では足すことしかできない。読み取りの複合語 `入出金明細`・`入出金履歴`・`入出金照会` だけは「出金」と読まない。**裸の「入出金」は通さない**。実際の同意ページで見つけた読み取りの語は、コードの `BENIGN_COMPOUNDS` に意図して1つずつ足す）／同意ページの文の指紋（空白を除いた sha256）が確かめ済みの物と同じ。項目が読めない時も「読み取りだけ」とは見なさない
- **止まる理由の語**: `password_wrong`（パスワード違い・打ち直し0回）／`locked`（ロック）／`scope_not_readonly`（権限が照会だけでない）／`terms_changed`（規約の文が変わった）／`unknown_screen`／`relink_menu_ambiguous`（Zaim の再連携が1つに決まらない・「解除」「リセット」しか無い）／`url_blocked`／`form_ambiguous`／`otp_unavailable`／`otp_again`／`agree_ambiguous`／`unknown_result`（押した後が分からない。もう押さない）／`session_error`。**止まったら**: 再ログイン台帳で止める＋同意の台帳を `stopped`（理由の語）＋依頼の行（kind は既存の `password_wrong`／`locked`／`unknown_screen`／`decision` だけ）＋行動の記録に理由の語。同じ回にやり直さない。解くのは人（再ログイン台帳の停止を解き、`--set-mode 口座id human` から）
- **同意の台帳への記録**: 同意を押した時に `bot_consent_at`・run・設定のハッシュ・結果（`returned`／`unknown`）を残し、行動の記録にも `consent_renew`／`renewed`。**「押した」だけでは同意日を動かさない**。翌日までの `--update` が「注意文が消え、最終更新が進んだ」のを見た時に、はじめて `granted_by: bot`（朝のまとめに「同意を更新しました」が1行）。押してから24時間を過ぎて通った更新は、ボットの成果と数えない（その間に人が直したかもしれないので不明のまま）。`armed_once` は、この確かめが取れた時だけ `auto` に上がる
- **見るだけ（`observe`）**: 同意ページに着くまで進み、ページの形（欄の名前・ボタンの文字・権限の項目・文の指紋）を `.jarvis_state/zaim_consent_observe.private.jsonl` に残して、**同意を押さずに閉じる**（規約の文そのもの・入れた値・4桁以上続く数字は残さない）。同じ止まりで見るのは1回。その回の同意は本人
- **値を出さない**: 番号・パスワード・確認コードは、戻り値・監査・行動の記録・台帳・見るだけの記録・例外のどれにも出さない（画面を動かす側の例外文は捨てる）。監査に残すのは、いつ・どの銀行・どこで止まったか・権限の項目の数・読み取りだけか・指紋が一致したか（数と真偽）
- **銀行を1つ有効にする順（段6b・1行ずつ）**: 写しの了承（1件ずつ）→ 写しの回 → 設定づくり → 見るだけの回 → 権限の文を本人に見せて了承 → 許可リスト・指紋を設定へ → dry-run → 1回だけ本番 → 定時。了承を取る時は「銀行の案内（保存しない）と合わないこと・補償が減る恐れがあること」を添える
- **テスト**: `python3 -m unittest scripts/tests/test_zaim_consent_renew.py scripts/tests/test_zaim_consent_ledger.py scripts/tests/test_relogin_p4.py`（偽の銀行・偽の画面・架空の値だけ。ブラウザ・保管庫・Supabase には触れない）

### B. 毎日 12:00（CSV＋学習。前年 metrics・MQ月次 refresh・エアウォレット確認は金曜のみ）

1. Zaim CSV export（Playwright・`zaim_playwright.lock` 共有）
2. finance／energy メトリクス push（既存 runner）
3. `jarvis_zaim_watch_runner.py` 本線: **learn → 品質検知 → 高確信度 apply → snapshot → changelog → push**
4. `/zaim` に「学習・修正された内容」が載る。人は違うときだけ「おかしい」

### C. 副合図・キュー

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
# 鮮度だけ
~/selenium_env/venv/bin/python scripts/jarvis_zaim_bank_sync_check.py
# stale 再接続（OTP 試行は明示時）
~/selenium_env/venv/bin/python scripts/jarvis_zaim_reconnect.py --from-stale [--try-otp] [--notify]
# Watch 一式（学習込み）
~/selenium_env/venv/bin/python scripts/jarvis_zaim_watch_runner.py
# 学習だけ dry-run
~/selenium_env/venv/bin/python scripts/jarvis_zaim_learn.py --dry-run --json
```

### D. FlowForge で作り込むときのノード対応（別チャット用）

| ノード案 | 既存スクリプト／手段 |
|---|---|
| 起動（火金09 / 毎日12 / キュー／人） | launchd / GHA / refresh_queue / 会話 |
| Zaim 更新日時の取得 | `jarvis_zaim_online_accounts.py --fetch`（読み取り専用・火金09:00 の runner が先に1回） |
| check | `jarvis_zaim_bank_sync_check.py` |
| stale 更新 | `jarvis_zaim_bank_sync_manual.py` / `reconnect`（Mac） |
| CSV | `zaim_csv_export`（Mac） |
| learn＋apply | `jarvis_zaim_watch_runner.py` |
| 投影 | Supabase push → `/zaim` |
| 報告 | `#ops`（異常時） |

**成功の見た目**: `/zaim` 冒頭が「遅れなし」、未確認の学習ピンは例外だけ、同じ店・同じ金額の繰り返し直しが減る。直し／学習時は `#report` に短報。

## 状態（作成・status変更時）

フォルダ名は変えない。`agents_registry.yaml` の `status` を直すときは**先にチャットで提案**し、了承後:

```bash
cd ~/git-repos && ~/selenium_env/venv/bin/python scripts/jarvis_agent_team_status_sync.py
```

詳細: ハブ [`CLAUDE.md`](../../CLAUDE.md) / [`22_運用状態の識別`](../../22_運用状態の識別_20261011.md)

## 6b. 試運転版（2026-12-21・余り枠シリーズ③・dry-run のみ）

流れ図 n01〜n31 の番号・順序は変えず、読むだけで動く所から試運転にした。**本番の定時・Zaim・Supabase・Slack には何も足していない**（定時は 2026-12-21 に §6b-2 の読むだけの見張りとして運用へ）。

```bash
cd ~/git-repos
python3 scripts/jarvis_zaim_freshness_613.py trial            # 手元の書き出し・キャッシュを読む
python3 scripts/jarvis_zaim_freshness_613.py trial --sample   # 架空の見本で動かす（~/.jarvis_state/613/sample_input）
python3 scripts/jarvis_zaim_freshness_613.py status           # 直近の要約
python3 -m unittest scripts/tests/test_zaim_freshness_613.py  # テスト（架空データ・一時フォルダのみ）
```

| 工程 | 試運転でやること | まだやらない |
|---|---|---|
| n01・n02 | 手動起動・停止スイッチ（`JARVIS_ZAIM_*_DISABLE`・`JARVIS_ZAIM_FRESHNESS_613_DISABLE`）を読む | 定時の登録 |
| n03 | `zaim_csv_weekly.json` の直近の取込結果を読む（取り込まない） | CSV の取込・Zaim ログイン |
| n04 | CSV の列・行数・最終取引日・前回試運転との行数差を判定（ok／stale／ng） | 本番 runner への組み込み |
| 鮮度 | `zaim_bank_sync.json`（30時間超で古い）・`zaim_online_accounts.json`（96時間超で古い）・連携切れを判定。読めなければ fresh にせず unverified | stale 更新（OTP 再接続）・押す操作 |
| n06・n07 | 重複の候補を**数えるだけ**（型B・同日同額。交通は対象外）。採用済み基準（n05）が未実装なので全件「迷い」 | 型A の再現・除外・まとめ・集計から除く操作（一切しない） |
| n26・n27 | run ごとに取込・CSV検証・鮮度・候補・失敗を別々に記録／候補0は成功に数えない | Supabase の run 一覧 |
| 上記以外 | `not_run` として理由つきで記録 | n05・n08〜n25（一部）・n28〜n31 |

- 記録: `~/.jarvis_state/613/`（`runs/<run_id>.json`・`daily_log.jsonl`・`latest.json`）。口座名・店名・金額は書かない（件数・状態・日付・伏せた印だけ）。見本は `latest.json` を上書きしない。
- 報告の型（共通）: 1行目 `【613 Zaim鮮度・二重取込係：…】状態｜件｜次`。試運転の間は Slack に投稿しない。
- 本番へ上げる前に要る物: ①流れ図 U1〜U3 の確認（Zaim 画面・型A/B の PR・Loopware /zaim の本番）②n05 の採用済み基準（Loopware）③CSV 取込の失敗（`session_expired`）が出た時の #ops 通知の確認（U10）④定時にするなら launchd/GHA の登録（松野さんの了承後）⑤昇格は `employee_buildout.py mark --id 613 --stage operational`（本人了承後）。

### 6b-2. 運用（2026-12-21〜・読むだけの見張りを定時に）

松野さんの選択「上げる（読むだけの見張りを定時に）」（アイテム520）。上げたのは**試運転の読むだけの見張り**だけ。二重取込の判断・反映（n05・n08〜n23）は未実装のまま（上の表の「まだやらない」は変わらない）。

- **定時: 毎日 13:00 JST**（12:00 の CSV 取込の後）。Orca の定時（登録は大佐）
- **事前チェック**（前例は `scripts/precheck_property_watch.py`・PR #1200。約束は [`73_定時の見張り_各室の書き方`](../../73_定時の見張り_各室の書き方_20261211.md)）:

```bash
cd ~/git-repos && python3 scripts/precheck_zaim_613.py   # 0=起こす 1=見送り。最後の行 seen=<CSVの行数> new=<理由の数> ...
```

  - 試運転（`trial`、起点は「定時（事前チェック）」）を1回流し、流す**前に**読んだ `~/.jarvis_state/613/latest.json`（前回）と比べる
  - 起こす: `failures` が1件以上／取込の失敗（`import_failed`）／鮮度の問題が新しく出た（`fresh_new:*`）・件数が増えた（`fresh_up:*`）・遅れの口座が入れ替わった（`stale_id_new`）／型B（未判断）の候補が増えた（`dup_b_up`）／CSV 検証 ng／読めない・形が変わった（`error=prev|trial|shape|unverified:*`。初回も前回なしで1回起こす）
  - 見送り: 前回と同じ問題だけ（再認証待ちの連携切れ・遅れが続いている、など）。同日同額の候補数の増減では起こさない（取引が増えれば自然に増える）。停止スイッチの日も見送り
  - AI を呼ばない・外へ送らない・Zaim／Supabase／本番の表に書かない。書くのは試運転の自分の記録（`~/.jarvis_state/613/`）だけ。60秒以内（試運転は50秒で打ち切り）
- **起きた時（AI）**: `python3 scripts/jarvis_zaim_freshness_613.py status` と `latest.json` を読み、Slack **#ops** に1通（1行目 `【613 Zaim鮮度・二重取込係：見張り】状態｜件｜次`・5行まで・件数と状態名だけ。口座名・店名・金額は書かない）。再認証が要るなら「人：Zaim で再認証」を次に書く。消す・まとめる・再接続の操作はしない
- テスト: `python3 -m unittest scripts/tests/test_precheck_zaim_613.py`（見送り・起こす・読めない）

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-10-09 | Phase D スタブ |
| 2026-10-14 | 指示書を本線配線で充填。役割に費目学習を明記。FlowForge 作り込み用に手順・4点・スクリプト対応を固定（status は候補のまま） |
| 2026-10-22 | 費目学習を店＋金額キー＋CSV前後差分に変更。食費等の自信あり誤分類も high 不一致なら自動直し。成功時 `#report` 短報 |
| 2026-10-22 | その他系は店名キー、それ以外は店+金額の二段に。Amazon／アオキ等は店名キー除外 |
| 2026-11-25 | 銀行連携ウォッチの誤検知を直した（ラコ #57）。CSV の最終取引日だけでは「取引がないだけ」を遅れと誤る（滋賀銀行が14日遅れ扱い）ため、Zaim 連携設定ページの「最終更新」・エラー表示も判定に加えた。取得は読み取り専用で火・金の既存 runner 内に1回（新しい常駐なし）。取れないときは従来判定に戻し明示。口座名が画面と合わないものは YAML `online_match` で結ぶ |
| 2026-11-24 | 作業フロー第1稿を作成（flow.md 全面改訂・flow.json・flow.html・chatgpt_review_pack.md）。重複（型A・型B・拡張＝判断キュー）と費目・内訳の学習を Loopware の判断ログへ。決定済み: 重複の既定対象・置き場=Loopware・既存773件の一括採用→新規は提案→承認・内訳の学習。docs のみ（コード・Zaim・実データは未変更）。status は変えていない |
| 2026-11-30 | 集計設定の自動直しで、保存直後の画面の再読み込みと確認の開き直しが重なると例外で全体が落ち、**保存できていても失敗扱い・残りの件も未実行**になっていた。中断だけ開き直す（最大3回）・想定外の失敗は1件ごとに記録して続行。読み方の注意: Mac の品質ウォッチは毎日昼の CSV を見るので、直した後も次の CSV まで同じ指摘が残る（今の状態はクラウド同期の最新 CSV か Zaim で確かめる）。銀行連携の「未検出」は CSV の支払元／入金先だけで見るため、取引行が出ない残高だけの口座は Zaim の更新日時一覧にあっても未検出になる（未修正） |
| 2026-11-30 | 銀行連携ウォッチの直し: CSV に取引行が無い口座（残高だけの口座など）も、Zaim の更新日時一覧にあればその日時で判定する（一覧に無い・取れないときは従来どおり「未検出」。上の行の未修正はこれで解消）。一覧が代表口座名＋ほかN件の表示で名前が合わない口座は、非公開の `.jarvis_state/zaim_bank_sync_watch.private.json` の `online_match` で接続に結ぶ（見本 `*.private.example.json`）。クラウド（GHA）は一覧も非公開ファイルも持たないので従来判定のまま |
| 2026-12-06 | CSV 取込みを毎日12:00に（火・金→毎日。前年 metrics・MQ月次 refresh・エアウォレット確認は金曜のみ。外部負荷を増やさない）。重複外しも取込みごとの毎日自動に（型Aのみ・1回5件まで。型Bは候補数を出すだけ。松野さん決定） |
| 2026-12-21 | 試運転版（dry-run）を追加（§6b）。`scripts/jarvis_zaim_freshness_613.py`・テスト。読むだけ・送信なし・削除なし・本番の表なし。二重取込は候補を数えるだけ。定時は未登録 |
| 2026-12-21 | 運用へ（アイテム520・松野さん選択「上げる（読むだけの見張りを定時に）」）。毎日13:00・事前チェック `scripts/precheck_zaim_613.py`・変化があった時だけ #ops（§6b-2）。registry status=運用 |
| 2026-12-26 | 連携設定ページの写し（火金09:00）が login_failed で止まり、手動口座の更新が「セッション切れ」になる直し。2つのスクリプトを CSV 取込みと同じブラウザの開き方にし、手動口座の更新はログイン画面なら1回だけ入り直す。403・画像認証は繰り返さない（§6 A） |
| 2026-12-29 | 09:00 の回が短い起床のネット未接続で落ちた（写しの取得・Todoist 起票）。runner の最初でネットを待ち、だめなら見送って同じ日のロック解除でやり直す（§6 A） |
| 2026-12-29 | ロック解除の回収は通知を一度も受け取れていないと分かったので、やり直しをやめ、runner が同じ回の中で起きるまで待つ形にした（§6 A） |
| 2026-12-31 | PayPayカードの「追加の質問（確認コード）」を、iMessage のコードで自動入力する形にした（松野さんの依頼・§6 A-2）。1日1回だけ更新を押し、質問が出た時だけ働く。前の期限切れの注意文が残っているせいで更新が押されない・押した直後に人待ちと誤判定するのも直した。火・金 09:00 の共有ロックの待ちを3分→10分に |
| 2027-01-01 | 同意の自動更新の枠組みを入れた（アイテム822 段6a・§6 A-6）。操作に `consent_renew` を足し（3つ→4つ）、対象選び・止まる条件・読み取りだけの確かめ・規約の文の指紋・台帳への「ボットが同意した」記録・dry-run を用意。銀行のページを開く実装・本番の設定・定時への配線は入れていない（どの銀行でも動かない） |
| 2027-01-01 | 同意の確かめを狭めた（§6 A-6）。「入出金」の例外を読み取りの複合語3つだけにし（裸の「入出金」は止まる）、禁止の語に 購入・売却・売買・注文・申込・申し込み を足した。パスワードの写しの了承は口座 id の一致を必須にした（サイトだけの記録は適用しない） |

## Slack は異常の時だけ（2026-12-11 松野さん「報告を減らす枠組み」）

下の古い「定例は #report」の記載より、この節が優先。正常・0件・前回と同じ中身は投稿しない。1投稿5行まで。

- 費目の自動直し・学習、重複除外の成功・戻し: 投稿せず `.jarvis_state/quiet_reports.jsonl` に控え。
- 投稿するのは、重複除外の失敗（`#ops`）と、GHA 日次取込の失敗・要再ログイン（`#report`。06:00 の回は出さず、09:30 の補欠か手動の回が失敗した時）。

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private` か GHA Secret。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。

- Zaim のログイン … 相手の `.env.jarvis_private`（GHA は Secret `ZAIM_LOGIN_EMAIL`・`ZAIM_PASSWORD`・`ZAIM_STORAGE_STATE_B64`）
- 口座の一覧 … `config/zaim_bank_sync_watch.yaml` と、非公開の `.jarvis_state/zaim_bank_sync_watch.private.json`
- 費目と品質の基準 … `config/zaim_category_catalog.yaml`・`config/zaim_quality_watch.yaml`
- 再ログインの設定 … `config/relogin_sites.yaml`（型だけ）と非公開の `.jarvis_state/relogin_sites.private.json`
- CSV の置き場 … 変数 `ZAIM_CSV_BASE_DIR`、見張りの記録 … `ZAIM613_STATE_DIR`
- 重複を自動で外す範囲（今は型Aだけ・1回5件まで）… 相手の了承を取り直す
- launchd のラベル名 … install スクリプトと plist に作った人の名前が入る。相手の名前に直す

## 入れる物の一覧

- Mac の Python 環境（runner の既定は `~/selenium_env/venv/bin/python`）と `pyyaml`・Playwright
- Zaim の契約（オンライン口座と CSV の書き出し）
- Supabase（`JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`）と、結果を見る画面 `/zaim`（`apps/loopware`・`apps/jarvis-dashboard`）
- launchd: `launchd/install_zaim_csv_weekly_launchd.sh`（毎日 12:00）・`launchd/install_zaim_bank_sync_friday_launchd.sh`
- GHA の定時: `.github/workflows/zaim-finance-sync.yml`
- 見張りの定時（毎日 13:00）は Orca。事前チェックは `scripts/precheck_zaim_613.py`。Orca が無い環境での代わりは未確認
