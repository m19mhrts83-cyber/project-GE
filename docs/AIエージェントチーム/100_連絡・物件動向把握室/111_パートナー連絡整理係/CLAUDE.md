# パートナー連絡整理係（111）

**作業を始めたら、まず [`PROGRESS.md`](./PROGRESS.md) を読む**（続き・未完了 TODO がここにある）。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/111](https://jarvis-dashboard-amber.vercel.app/agent-team/111)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_AZNxdNkT5-DNZyL5pK4AMrbj](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_AZNxdNkT5-DNZyL5pK4AMrbj)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_AZNxdNkT5-DNZyL5pK4AMrbj](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_AZNxdNkT5-DNZyL5pK4AMrbj)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図（あれば）: [`flow.md`](./flow.md)

複数ツール（Claude Code / Cursor / Codex / FlowForge 等）から同じフォルダを開いて使う指示書。  
直した運用知見は**このファイルに追記**する（チャットだけの修正にしない）。

人が見る場所: [`運用メモ_人が見る場所.md`](./運用メモ_人が見る場所.md)（Jarvis／代行AI必読）

## 1. 役割

- **やること**: パートナー連絡の取込 → 正本差分の判定・要約 → **更新時のみ** Slack `#report` へ合流報告
- **やらないこと**: 了承なしの対外送信・秘密の再掲・勝手な完了 close・815への返信提案・**Notion への要約／ワークログ記録**・更新ゼロの「特になし」連投・**Todoist `create-task`（起票本線は312）**
- **地場業者返信**は本係のパートナー `#report` に混ぜない。Slack `#consult` の **業者返信カード**（送信／編集／返信なし）で扱う → `docs/KURASHIFT_業者返信_Slack操作_20261019.md`（**516**）
- **一般メール要対応**（返信／見送り／Todoist）は **116** の `#consult` カード本線 → `docs/Jarvis_メール要対応_Slack操作_20261019.md`

## 2. 動き出す合図

- [x] **時間（本線・昼）**: 11:50 JST（GitHub Actions）
- [x] **時間＋起動（本線・夜）**: 20:30 以降に Mac を開いたとき（未実施なら）
  - 自動は **1晩1回まで**（失敗しても再試行しない・同時実行はロックで弾く）。失敗後の再実行は `jarvis_partner_night_pipeline.py --apply --push --force`
- [x] **人が頼む（副）**: 「パートナー確認して」
  - **ウェイクワード**: 「パートナーからのメールなどを確認して」
  - 上記は Gmail だけの確認ではなく、**Gmail／Chatwork／LINE／メッセージ（必要に応じて iMessage・MailGates・くらさぽ）を最新化して横断確認する依頼**として扱う。
- [x] **iMessage 自動取込（launchd・2026-11-28〜）**: `com.matsunoma.jarvis.imessage-poll` が **20分おき**に `imessage_to_yoritoori.py` を実行（処理済み ROWID で二重なし）。ログ `~/Library/Logs/jarvis_imessage/`。**フルディスクアクセス要**（実行する python の実体に付与。読めない・連続2回失敗は #ops に1回だけ、復旧で1行）。
  - **自分の送信文も残す（2026-12-11〜）**: iPhone/Mac から送った文（is_from_me）を `自分から送信（SMS/iMessage）` で記録。受信は従来どおり `相手から返信（SMS/iMessage）`。`yoritoori_send.py` 等が先に書いた送信と同じ文が前後15分にあれば書かない（二重なし）。リアクション（いいね等）は残さない。過去分は補完済み（2026-12-11）：2026-05-01 以降 76件、それより前 226件（`--backfill-sent --since 2015-01-01`。短時間に同じ文を2回送った8件は1件として扱った）。再実行で追記0件を確認。
- [ ] 何かが届いたら（将来）

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | 差分要約・報告文面 |
| 外部連携（API/GHA） | ○ | 昼: Gmail＋Chatwork → `5.やり取り.md` |
| CLI / Mac | ○ | 夜: LINEグループ等（CHRLINE／公式エクスポート）。QR時は人 |
| 画面操作 | △ | 夜: ダッシュボードを開く（表示）。送信・課金は人 |

**秘密**: 値は MD に書かない。Webhook URL 等は `.env.jarvis_private` のみ。  
**人が確かめる（必須）**: 報告材料の読み直し・返信要否・送信了承。お金・外に出す・消す。

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 完了報告 | Slack `#report` は**失敗（🔴/🟡＝要対応）がある時だけ**。正常（🟢・件数だけ）は出さず控えのみ（控えは GHA の実行履歴と heartbeat。`reports/` は 12/4 以降書かない）（2026-12-11〜 大佐の決定・松野さん了承。設定・戻しは `scripts/jarvis_report_quiet_100.py` の「差し替え」行）。旧: 更新時のみ・運用確認〜10/18はゼロ日も1行 |
| 要判断・相談 | Slack `#consult` |
| Webhook（秘密） | env キー名のみ（URLは書かない）: `SLACK_WEBHOOK_REPORT` 系 |

文面・項目の正本: [`report_consult.md`](./report_consult.md)（特記のみ・失敗人間語）  
ダメ出しの繋ぎ: [`28_Slackダメ出しの繋ぎ_20261015.md`](../../28_Slackダメ出しの繋ぎ_20261015.md)

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | Jarvisに依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

## 5. 成果物の置き場

- **やり取り正本**: OneDrive `26_パートナー社への相談/*/5.やり取り.md`（詳細はここだけ見ればよい）
- **人が動く入口**: Slack `#report`（受動）＋ **Gmail 要対応**（能動）→ 指示は Jarvis／代行へ
- **横断俯瞰（夜）**: Jarvis ダッシュボード（815は `/openchat`・返信提案しない）
- **Notion**: **使わない**（要約ログ・ワークログノードなし）
- **このフォルダ**: `flow.md` / `report_consult.md` / `運用メモ_人が見る場所.md` / `links.md` / `reports/`

## 6. 作業手順（一本の流れ・必ずこの順）

外部ツール（GHA／launchd）と AI は**別線にしない**。取込手段が違うだけの**分岐→合流**。

1. **枠判定**: 昼／夜／副合図のどれか
2. **取込**（枠に応じて）
   - 昼: Gmail＋Chatwork のみ → `5.やり取り.md`
   - 夜: ダッシュボードを開く ＋ LINEグループ（Tcell／LEAF／823）。必要なら iMessage・MailGates・くらさぽ
   - 815オプチャは本係の `#report` に載せない（ダッシュボード別枠）
3. **正本突合**: `5.やり取り.md` と突き合わせ、未反映の新規差分だけ残す
4. **差分要約**（更新があるとき）: 物件・契約論点／要対応のメモ。宿題は **312へ渡す**（起票案の提示まで可）。**`create-task` はしない**（Todoist起票本線は [`312`](../../300_品質・タスク運用管理室/312_Todoist起票整理係/CLAUDE.md)。111側の再検討で要すれば変更）
5. **人確認**: 松野が `5.やり取り.md` と Gmail 要対応を見る（夜はダッシュボードも）
6. **合流出口**: 更新があるときだけ Slack `#report`（枠・チャネル別件数・失敗・相談有無）
7. **送信**は別係・了承後のみ（この係では送らない）

**更新ゼロなら 4〜6 の Slack は送らない。**

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-10-09 | ビルダー構成に合わせ候補フォルダ作成 |
| 2026-10-10 | 定時レポート（昼GHA／夜Mac）へ FlowForge・正本 MD 見直し |
| 2026-10-10 | 人が見る場所: MD正本＋Slack受動＋Gmail能動。Notionワークログ不要 |
| 2026-10-10 | FlowForge 一本合流・Notion削除確定。エージェント指示を最終フローに同期 |
| 2026-10-11 | 定時実装クローズ: links/reports・夜ダッシュボード同梱・unlock/朝取りこぼし |
| 2026-10-26 | 夜枠の重複起動を修正（朝取りこぼし回収が実行中・失敗中に2分おき再起動→ダッシュボード／LINE QR が多数出ていた）。ロック＋`last_attempt_date` で1晩1回 |
| 2026-10-10 | Slack Incoming Webhook 3本（REPORT/CONSULT/OPS）設定・テストOK。`jarvis_partner_slack_report.py` 追加 |
| 2026-10-10 | 昼パイプライン＋GHA 11:50（`jarvis_partner_day_pipeline` / `jarvis-partner-day-report.yml`） |
| 2026-10-10 | GHA に Gmail credentials 展開を追加（dry_run 失敗の修正） |
| 2026-10-10 | 昼 dry_run 緑。夜枠パイプライン＋launchd 20:30（`jarvis_partner_night_pipeline`） |
| 2026-10-10 | **初版開発完了**→運用確認フェーズ。並列取込・Gmail絞り・export skip・報告文面判断向け・LLM不使用 |
| 2026-10-15 | ゼロ日は1行／特記のみ。失敗を人間語化（`line exit=N` 等） |
| 2026-10-21 | Todoist create は312本線。111は宿題渡し・案提示まで（再検討余地） |
| 2026-10-27 | 「パートナーからのメールなどを確認して」を全チャネル最新化（Gmail／Chatwork／LINE／メッセージ等）のウェイクワードとして明文化 |
| 2026-12-08 | 夜の点検（Orca「111 夜のまとめ」21:10 の precheck `scripts/jarvis_111_night_precheck.py`）に **日中便**（GHA `jarvis-dashboard-gmail-triage` の取込が今日 9〜18時に1回も成功していない晩だけ起こす。遅延便が夜に来ても誤起動しないよう窓は18時まで）と **LINE オープンチャット取込の抜け**（`scripts/jarvis_night_precheck_openchat.py`・30日で取り直せなくなるので期限まで残り日数を出す）を追加。114・116 も同じ precheck で見る。手順は `docs/運用コマンド一覧.md`「111 夜のまとめ」の節（松野さん決定 12/8） |

## 夜枠のスキップ・0件の見え方（2026-11-27 件127）

- 夜（20:30）に取込が **スキップ／0件／失敗** の晩は、`#ops` に1行（`【111 …】状態（理由）｜件:—｜次:…`）。1件以上・失敗なしの晩は出さない。`#report` の ⚠️（失敗の人間語）は従来どおりで、重ねない（別の出口）。
- 実績は `.jarvis_state/partner_111_night_history.jsonl` に1晩1行（件数・理由・#ops 文面）。`~/Library/Logs/jarvis_partner_111_night/night_*.log` は 11/27 00:16 に他の複数ログ置き場（bucho_bridge・todoist_comment 等）と一緒に一括で 0 バイトにされていた（夜スクリプト自身は書いている。切り詰めた主は未特定）ので、実績はこちらを見る。
- OneDrive 書込で回転した refresh_token は、`launchd/ms_graph_refresh_gha_sync_runner.sh` が1時間ごとに `jarvis_ms_graph_sync_refresh.py --push-gha` へ流す（回転ファイルが無ければ何もしない。失敗時だけ `#ops`）。ログ: `~/Library/Logs/jarvis_ms_graph_sync/sync.log`。
  - 間隔の根拠: 回転は Mac の Graph 書込のたびに起き（`~/.jarvis_state/ms_graph_new_refresh.env` は 11/27 07:33 に未反映のまま残っていた）、Microsoft 側の refresh は使わない期間が約90日で切れる。1時間なら GHA が古い鍵を持つ時間は短く、無風時のコストはファイル有無の確認だけ。
  - 登録（マージ後に松野さん側）: `~/git-repos` を main に pull → `launchd/install_ms_graph_refresh_gha_sync_launchd.sh`。確認は `launchctl print gui/$(id -u)/com.matsunoma.jarvis.ms-graph-refresh-gha-sync`。外す時は `launchctl bootout gui/$(id -u)/com.matsunoma.jarvis.ms-graph-refresh-gha-sync`。

## 人に渡す時に変える所

- やり取り取込・送信（`gmail_to_yoritoori.py`／`yoritoori_send.py`）: `GMAIL_ESTATE_EMAIL` は自分の送信者判定・認可案内・送信時のログインヒント、`GMAIL_ADMIN_EMAIL`・`JARVIS_M19M_ADDRESS` は自分の送信者判定。既存の変数を共用する。3つのどれかが無いと取込は止まる。自社ドメインは `GMAIL_ADMIN_EMAIL` から決める。
- 読取は `scripts/jarvis_personal_config.py`。環境変数を優先し、未設定・空なら `JARVIS_ENV_FILE` → リポ直下 → `~/git-repos` の `.env.jarvis_private`。実値の既定は持たない。引き渡し先では非公開の設定に自分の値を入れる。
- 100室の定時報告（`jarvis_report_quiet_100.py`）: `SLACK_CHANNEL_REPORT` は報告先、`SLACK_CHANNEL_AI_HUB` は連携スレッド先。上と同じ設定読取を使い、投稿条件・本文・件数上限は従来どおり。`SLACK_CHANNEL_AI_HUB` が無いと投稿せず、ログに変数名を出す。

書き方の手本: [`docs/人に渡せる作り_書き方の手本_20261212.md`](../../../人に渡せる作り_書き方の手本_20261212.md)。値はここに書かない（本物は `.env.jarvis_private`・GHA Secret）。変数の名前は [`config/personal.example.env`](../../../../config/personal.example.env) の「100室」の段。

- 変数 `GMAIL_ADMIN_TOKEN_PATH` … 相手の管理者 Gmail の OAuth トークンの置き場（未設定だとコード既定のファイル名を読む。下の「定数」参照）
- 変数 `CONTACT_LIST_PATH` … 相手のパートナー連絡先一覧（YAML。Chatwork のルーム・LINE グループ・iMessage の電話番号の振り分け元）
- 変数 `YORITOORI_BASE_PATH` … 相手のやり取り正本（`5.やり取り.md`）が並ぶパートナー相談フォルダ
- 変数 `MS_GRAPH_USER_UPN`・`MS_GRAPH_DRIVE_ID` … 相手の OneDrive（GHA の昼便が Graph で書く先）
- 変数 `JARVIS_DASHBOARD_URL` … 夜枠で開く相手のダッシュボード
- Slack の出口 … 相手のワークスペースの Webhook（`SLACK_WEBHOOK_AI_TEAM_REPORT`／`_CONSULT`／`_OPS`）。値は Secret
- まだ変数になっていない所（渡す前に変数へ出すのが残り）:
  - パートナー相談フォルダの相対パス … 定数 `PARTNER_BASE_REL`（`scripts/jarvis_gha_partner_gmail_yoritoori.py`・`scripts/jarvis_gha_partner_chatwork_yoritoori.py`・`scripts/jarvis_comm_hub.py`）
  - OneDrive の Mac 上の置き場 … `Path.home()` 以下の CloudStorage フォルダ名がコードに固定（同上）
  - 管理者 Gmail トークンの既定ファイル名 … 同上の `MANUAL` 置き場の既定名
  - iMessage 取込の連絡先 YAML と処理済み記録の置き場 … `215_kamiooya/C1_cursor/1b_Cursorマニュアル/imessage_to_yoritoori.py` の `CONTACT_YAML`・`PROCESSED_JSON`
  - 夜枠で取る LINE グループ … 夜のパイプラインと連絡先一覧の側で決まる（相手のグループに差し替え）
  - Python の場所 … 夜・iMessage の runner が `~/selenium_env/venv/bin/python` を既定にしている（iMessage は変数 `JARVIS_PYTHON` で変えられる）
  - launchd のラベル名 … 各 install スクリプトの `LABEL`（作った人の名前が入る。動くが、相手の名前に変えるならここ）
- 時刻 … 昼 11:50（`jarvis-partner-day-report.yml` の cron）、夜 20:30（`install_partner_111_night_launchd.sh`）。相手の生活時間で変える
- 未確認: 連絡先一覧.yaml の項目の全部（相手向けの空の見本は未作成）

## 入れる物の一覧

- 対象の Gmail スクリプトと同じリポの `scripts/jarvis_personal_config.py`（標準ライブラリのみ）。Gmail 側の追加依存は `215_kamiooya/C1_cursor/1b_Cursorマニュアル/requirements_gmail.txt`。
- 非公開設定: 上記の環境変数。`config/personal.example.env` は名前と用途の見本で、値は空。Mac では `~/git-repos/.env.jarvis_private` も読める。送信の前には従来の人の了承が必要。

- Python 3.11（GHA）／Mac は `~/selenium_env/venv` の Python。足す物: `google-api-python-client`・`google-auth-httplib2`・`google-auth-oauthlib`・`supabase`・`pyyaml`・`requests`・`msal`（GHA の pip 行と同じ）。GHA は二重実行の見張り `_kick-guard.yml` も使う
- Google の認可: 管理者 Gmail の OAuth（GHA は Secret `GMAIL_CREDENTIALS_B64`・`GMAIL_ADMIN_TOKEN_B64`。中身の型は書かない・取り直し・点検は `docs/運用コマンド一覧.md` の「Gmail token ヘルス」）
- Chatwork の API トークン（Secret `CHATWORK_API_TOKEN`）
- Microsoft Graph のアプリ登録と refresh token（Secret `MS_GRAPH_CLIENT_ID`・`MS_GRAPH_CLIENT_SECRET`・`MS_GRAPH_TENANT_ID`・`MS_GRAPH_AUTHORITY`・`MS_GRAPH_REFRESH_TOKEN`）
- Supabase（Secret `JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`）と Slack（`SLACK_BOT_TOKEN`・上の Webhook 3本）
- GHA の定時: `.github/workflows/jarvis-partner-day-report.yml`（昼 11:50 JST）・`jarvis-dashboard-gmail-triage.yml`（05:00＋日中便）
- launchd（Mac）: `launchd/install_partner_111_night_launchd.sh`（夜 20:30 以降）・`launchd/install_imessage_poll_launchd.sh`（20分おき・フルディスクアクセス要）・`launchd/install_ms_graph_refresh_gha_sync_launchd.sh`（1時間ごと）
- LINE（夜枠）: `line_unofficial_poc/` の CHRLINE 一式（入れ方は 112 の同じ節）
- launchd（Mac・追加）: `launchd/install_line_export_poll_launchd.sh`（LINE 公式エクスポートの取込）
- Mac の Python 環境: Gmail は `215_kamiooya/C1_cursor/1b_Cursorマニュアル/requirements_gmail.txt`。他に要る物は未確認（夜のパイプラインを dry-run して不足を見る）
- `gh` CLI（ログイン済み。回転した Graph の refresh token を GHA Secret へ戻すのに使う）
- OneDrive アプリ（Mac に同期。ローカル読みの予備）
- Orca「111 夜のまとめ」21:10 の precheck（`scripts/jarvis_111_night_precheck.py`）。Orca が無い環境での代わりは未確認
