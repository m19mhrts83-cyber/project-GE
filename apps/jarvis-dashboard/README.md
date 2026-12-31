# Jarvis Dashboard（自分用）

Next.js + Supabase Auth（メール／パスワード）。プロジェクト `jarvis-dashboard`。

## ローカル

```bash
cd ~/git-repos/apps/jarvis-dashboard
# .env.local は .env.example を参考に JARVIS_SUPABASE_* から埋める
npm run dev   # http://localhost:3001
```

ログイン: 松野さんは本人のログイン。ボットは `.env.jarvis_private` の `JARVIS_DASHBOARD_LOGIN_EMAIL` / `JARVIS_DASHBOARD_PASSWORD`（ボット用。承認は押せない）

## 左ナビの見出し開閉（C案）

- ホームは先頭固定。残りは「毎日・暮らし／大家業／AIチーム／お金／資料・設定」の5見出しで開閉する。初回は閉じた状態。
- 閉じても、よく使う1〜2個と現在ページ（子ページを含む）の入口は表示する。全入口のリンク先・バッジ・外部リンクの開き方は維持する。
- 分類とよく使う入口は `lib/sidebarNav.ts` の `SIDEBAR_GROUPS` に集約。現時点では手動選定で、利用回数の計測は行わない。検索パレットの分類は既存の `lib/nav.ts` のまま。
- 開閉は `localStorage` の `jarvis.sidebar.groups.v1` に保存。読み書き失敗・壊れた値でもナビ操作は継続できる。
- 見出しは `button`（`aria-expanded`・`aria-controls`）で、Tab／Enter／Space で操作できる。ナビにラベルと現在ページの `aria-current` を付ける。

## スカイダイブ（`/skydive`・アイテム651・2026-12-26）

- 左ナビ「AIチーム」→「スカイダイブ」。ChatGPT の Mac 画面操作の、呼び出し方・登録の状態・頼む仕事・使う枠を見るだけの画面。
- 自動: `scripts/jarvis_skydive_snapshot.py --push` が Mac の音声コントロールの独自コマンド（スカイダイブ関係だけ）、スカイダイブの仕事の記録（題名・渡した言葉・状態。アプリが一覧から外した物は件数だけ）、版を読み、`sync_meta.skydive_now` に写す。起動は `launchd/main_checkout_sync_runner.sh`（約30分ごと）に相乗り。Mac の設定は読むだけ。
- 手入力: `config/skydive_manual.json` の1ファイル（枠の説明・登録するはずのコマンド・これから頼む仕事・動作確認の日 `verified_on`）。公開リポなので秘密・取引先名は書かない。
- 登録したコマンドは次の写しで「登録済み」に変わる。「動作確認済み」は `verified_on` を書いた時だけ。読めなかった時は「未登録」や0件にせず「読めない」と出す。
- 渡した言葉はメールアドレスと長い数字を伏せてから写す。直近20件だけで、写すたびに置き換える。

## Mac → Supabase push

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
/Users/matsunomasaharu2/selenium_env/venv/bin/python scripts/jarvis_dashboard_push.py
```

夜間トリアージ後にも自動 push（`JARVIS_SUPABASE_SERVICE_ROLE_KEY` があるとき）。

## /agent-team「チームの構成」「自動化の取り組み」

- 元は `data/agentAutomation.json`（手で直す）。隊長と専任の名前だけは `agentTeam.json` のボット一覧から出る
- 互助会に共有する一覧のリンクは `share.url` の1か所。差し替えたら `link_version` と `link_note` も直す（`link_note` は空でよい）
- 共有する物の印は各項目の `shared`。`jobs` は定時の見張りの id で、合計と `snapshot.unlisted.jobs`（一覧に載せない家計・家族などの分）を足して `snapshot.total` と合わないと `npm test` で落ちる
- いまの色は `/schedule-watch` が正。こちらは `snapshot.at` の時点の記録
- 公開リポなので、会員名・取引先・物件・金額・秘密は書かない

## /agent-team「いま、誰が・いつ・何を自動でしているか」

- 時刻・曜日・何をするか: `data/agentTeamSchedule.json`（出どころはファイル先頭の `_source`）。**予約（Orca・launchd・GitHub の cron）を変えたらここも直す**
- 社員の名前と状態・隊長・Grok 部長の名前は `data/agentTeam.json`、顔は `data/slackCaptainFaces.json` から引く。停止・廃止の社員は出ない
- 組み立ては `lib/agentTeamSchedule.ts`、画面は `components/agent-team/TimelinePanel.tsx`。参照切れは `npm test` で落ちる
- 公開リポなので、取引先名・物件名・金額・個人名は書かない

## /schedule-watch「定時の見張り」（アイテム419）

- 全室の定時（Orca・GitHub・Mac の launchd）が動いているかを、室ごとに 🟢異常なし／🟡空振りの疑い／🔴異常・失敗／⚫止まり／⚪見張りなし で出す。KPI タブの「定時実行の健全さ」カードから開く
- 表は `schedule_heartbeats`（`supabase/migrations/20261214_schedule_heartbeats.sql`・service_role のみ）と `sync_meta.schedule_watch_meta`。書くのは Mac の `scripts/jarvis_schedule_watch.py`（30分ごと・AI なし）。画面は読むだけ
- 集計は `lib/scheduleWatch.ts`。収集が2時間より古い時は、状態を信じず ⚫ として出す
- 設定（判定の日数・持ち主の室）は `config/schedule_watch.yaml` の1か所。各室の書き方は `docs/AIエージェントチーム/73_定時の見張り_各室の書き方_20261211.md`

## 本番 URL

https://jarvis-dashboard-amber.vercel.app/

朝の自動オープンは `JARVIS_DASHBOARD_URL`（`.env.jarvis_private`）を優先。

### Jarvis Cloud / Gemini（見直し・聞く）

UI の既定は **自動**。APIキーの存在だけでは外部APIを使わず、明示許可された経路だけを軽量順に試す。手動で **Jarvis Cloud**／**Gemini** も選べる。

| 画面 | 本線 | フォールバック |
|---|---|---|
| パートナー下書き見直し | Cloud Agent | Mac `jarvis_triage_cursor_revise_worker.py`（通知付き） |
| タスク／ウォッチ／メール要約「聞く」 | 自動: 許可済みGemini 1回 → 許可済みCloud 1回 | ローカル用コピー ＋ Mac `jarvis_card_cursor_ask_worker.py` |

自動利用は `ASK_AUTO_ALLOW_GEMINI=1` / `ASK_AUTO_ALLOW_CLOUD=1` を個別設定した経路だけ。両方未設定または失敗時はローカル引き継ぎ。API料金と定額プランの利用枠は別として扱う。切替時はバナーで経路を表示する。試す順は R4（コスパ順）: `ASK_COST_GEMINI` / `ASK_COST_CLOUD` に `free`・`flat`・`metered` を入れ、追加費用ゼロ→軽い→重い→従量の順。未設定は従量扱い。

Askは60秒の短期キャッシュ（認証利用者＋対象＋入力全文＋経路設定）を使い、資料や質問が変われば失効する。`ask_usage`ログは経路・結果・入力文字数・時間のみで本文を含めない。集計は `python3 scripts/jarvis_ask_usage_summary.py <server.log>`。

### 聞くの文脈ソース（注入型）

**Web／no-repo Cloud は OneDrive・Google Drive・ローカル path を直接見ない。**  
Server Action が読んでプロンプトに注入する（`lib/askContextBundle.ts`）。

| ソース | 既定オン | Vercel 秘密 |
|---|---|---|
| カード／コメントスレ | 常時 | `JARVIS_SUPABASE_*`（既存） |
| 神大家 kamiooya-qa | 運営／戸建／物件レーン | `SUPABASE_URL` + `SUPABASE_SERVICE_ROLE_KEY`（**運営 PJ・読取のみ**） |
| OneDrive `5.やり取り.md` | partner／物件レーン | `MS_GRAPH_CLIENT_ID` / `REFRESH_TOKEN` / `AUTHORITY` |
| admin Drive／NotebookLM | 手動オン | `GDRIVE_CLIENT_ID` / `SECRET` / `REFRESH_TOKEN` / `NOTEBOOKLM_FOLDER_ID`（`jarvis_gdrive_admin_login.py`） |

失敗したソースは notice のみで聞く自体は続行。同じ根拠ブロックをローカルコピー／Mac キューに同梱する。タスクカードと状況ウォッチの両方で、必要なソースをチェックしてから聞ける。

### Cloud Agent「聞く」のツール

Cloud Agent には、Server Action で集めた文脈に加えて、必要な MCP ツールをインラインで渡せる。

| 設定 | 内容 |
|---|---|
| `CURSOR_CLOUD_ASK_ENABLE_TAVILY=1` | `TAVILY_API_KEY` を使い、Tavily MCP（`https://mcp.tavily.com/mcp`）を「聞く」Cloud Agent に渡す |
| `CURSOR_CLOUD_ASK_MCP_SERVERS_JSON` | 追加 MCP server 定義。JSON 配列、または `mcp.json` 形式のオブジェクト。`headers` / `env` の `${ENV_NAME}` は実行時に展開。Cloud Agents REST へは `{ name, ... }[]` で送る |

例:

```env
CURSOR_CLOUD_ASK_ENABLE_TAVILY=1
CURSOR_CLOUD_ASK_MCP_SERVERS_JSON=[{"name":"docs","type":"http","url":"https://example.com/mcp","headers":{"Authorization":"Bearer ${DOCS_MCP_TOKEN}"}}]
# または {"docs":{"type":"http","url":"https://example.com/mcp","headers":{"Authorization":"Bearer ${DOCS_MCP_TOKEN}"}}}
```

Cloud 側の指示では書き込みツール利用を禁止し、事実確認が必要なときだけ読み取り系 MCP/Web 検索を使う。

```bash
# Mac Worker（一度だけ・revise と ask を同じ runner）
~/git-repos/launchd/install_cursor_revise_worker_launchd.sh
# 手動:
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
/Users/matsunomasaharu2/selenium_env/venv/bin/python scripts/jarvis_triage_cursor_revise_worker.py
/Users/matsunomasaharu2/selenium_env/venv/bin/python scripts/jarvis_card_cursor_ask_worker.py
```

ログ: `~/Library/Logs/jarvis_night_triage/cursor_revise.*.log`  
キー発行: https://cursor.com/dashboard/api → `.env.jarvis_private` と Vercel に `CURSOR_API_KEY`

### NotebookLM 作業セット

サイドバー **NotebookLM** → `/notebooklm`。Mac で localhost ヘルパー（`127.0.0.1:8766`）が動いていれば Finder（`200_NoteBookLM`）＋ NotebookLM を一括オープン。未起動時は Web リンクのみ。

```bash
~/git-repos/launchd/install_notebooklm_workbench_launchd.sh
```

設定: `config/notebooklm_workbench.yaml`／任意 `NOTEBOOKLM_DRIVE_FOLDER_URL`。

ブラウザのNotebookLMログイン、AIツールのNotebookLM MCP、Drive検索は別セッション。
ブラウザでノートが開けてもMCP認証済みとは判定しない。315はそれぞれの接続アカウント、
認証状態、最終確認時刻を別項目で記録する。

### アプリ・プロンプト集（`/apps`）

サイドバー **アプリ・プロンプト集**。自作アプリ・MyPrompt・NotebookLM の入口一覧。正本 `config/apps_prompts_catalog.yaml`（表示用 JSON と同期）。**Prompt Share（チャプロ代替）**: https://prompt-share-taupe.vercel.app 。周辺MAP自動作成の Raimo 入口: https://ma-qr4gudwmgqtg.raimo-app.buzz

### 課金／SaaS（`/billing`）

サイドバー **サブスク・課金**。正本 `config/subscriptions.yaml` → `jarvis_subscriptions_push.py --push`（`jarvis_dashboard_push.py` にも同梱）。

- push 時に `.jarvis_state/subscriptions_snapshots/YYYY-MM.json` と `sync_meta.subscriptions_monthly_summary` を更新
- `/billing` 先頭に確認サマリー（新規・金額変更・注視・前月比）
- 月次促し（1〜8日）: `jarvis_billing_monthly_check.py` / `--mark-done`

### 設計メモ・引き継ぎ

- 本体: [`docs/Jarvis_Dashboard_設計メモ_20260801.md`](../../docs/Jarvis_Dashboard_設計メモ_20260801.md)
- NotebookLM 投入: [`docs/Jarvis_Dashboard_NotebookLM投入_20260801.md`](../../docs/Jarvis_Dashboard_NotebookLM投入_20260801.md)
- Drive: `200_NoteBookLM/05_Jarvisダッシュボード_設計と引き継ぎ/`

### 見た目（Personal Board デザインシステム・2026-11-07〜）

- 正本: Claude の Design System「Personal Board」https://claude.ai/artifact/F9dySGWWbRcU6yT3WW4nJj （Jarvis と KURASHIFT 共通の部品、テーマは別。判断ログ＝ループウェアの考え方もここ）
- 実装: `app/theme-jarvis.css` を `globals.css` の後に読み込み、色・背景グラデーション・すりガラスのカード・紺のサイドバー・注目カードだけを上書き。いまは **jarvis-light**（明るい本文＋紺のサイドバー）
- アイコン: `components/Icon.tsx`（線アイコン、外部ライブラリなし）。メニューのアイコンは `lib/nav.ts` の `icon`
- 注目カード: ホーム最初のピン（`HomePinBanner` の1枚目）を `OpsPinCard focus` で「いまやること」表示。注目は1画面1つ
- 次: `globals.css` の固定色（約300か所）をトークン化 → ダーク版（jarvis）切替、判断ログ（Good/Bad＋理由タグ＋一言）を「確認しました」系ボタンに付ける

### 収集の役割分担

| 経路 | 内容 |
|---|---|
| Mac | パートナー MD・CHRLINE・フル夜間トリアージ・状況ウォッチ全文 → push |
| GHA Gmail | admin INBOX 未返信候補 → `triage_items`（`jarvis-dashboard-gmail-triage.yml`） |
| GHA Watch | 収集鮮度・WeStudy CI など API 完結項目 → `watch_status`（`jarvis-dashboard-situation-watch.yml`） |
| Cloud Agent | 対話本線。Notion／NotebookLM は Cloud MCP。手順: `docs/Jarvis_Cloud_Agent.md` |
| 表示 | 本 Vercel アプリ（取得経路・Mac/GHA 時刻を概要に表示） |
| Mac 電力CF | `jarvis_energy_cf_collect.py` → `energy_cf.json`＋`metrics`（エネワン／売電／オリコ） |

### 電力・太陽光 CF

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
python scripts/jarvis_energy_cf_collect.py --push
```

設定: `config/energy_cf.yaml`。状況ウォッチ＋`/metrics` に表示。

### OneDrive Graph（レーン GHA・委任）

原本は個人用 OneDrive。GHA／Cloud は **委任＋refresh**（手順正本: `docs/Jarvis_OneDrive_Graph.md`）。

1. Azure でアプリ登録（個人 Microsoft アカウント・パブリッククライアント）
2. 委任: `Files.Read` / `Files.Read.All` / `offline_access` / `User.Read`
3. `.env.jarvis_private` に `MS_GRAPH_CLIENT_ID` / `MS_GRAPH_AUTHORITY=consumers` / `MS_GRAPH_REFRESH_TOKEN`
4. `python scripts/jarvis_ms_graph_device_login.py` → `python scripts/jarvis_onedrive_graph.py --probe`
5. `python scripts/jarvis_ms_graph_secrets_to_gha.py` → `gh workflow run jarvis-dashboard-lanes.yml`
6. refresh 回転: `python scripts/jarvis_ms_graph_sync_refresh.py --push-gha`

Mac のみ: Graph 未設定時はローカル CloudStorage へフォールバック。Journal（Google Drive）は GHA スキップ。

### Auth Site URL

パスワードログインは現状どおり可。OAuth／マジックリンク用に揃えるなら:

```bash
# Access Token（Dashboard → Account → Access Tokens）を jarvis_private の SUPABASE_ACCESS_TOKEN へ
python scripts/jarvis_supabase_auth_urls.py
```

403 のときは手動: [URL Configuration](https://supabase.com/dashboard/project/idkdqneutpvkhxhpjtgc/auth/url-configuration)  
Site URL = `https://jarvis-dashboard-amber.vercel.app`、Redirect に `/auth/callback` と localhost:3001。


## Vercel デプロイ（Phase 3・iPhone 閲覧）

**本番自動デプロイ**: Vercel プロジェクト `jarvis-dashboard` は GitHub `m19mhrts83-cyber/project-GE` に接続済み（Root Directory = `apps/jarvis-dashboard`、Production Branch = `main`）。`main` への merge / push で本番へ自動デプロイ。モノレポの別アプリは `project-ge`（`apps/kamiooya-qa-web`）側。

**通知と試し版を止めた（2026-12-02）**: `vercel.json` の `github.silent: true` で PR・コミットへの Vercel のコメントを止め、`git.deploymentEnabled` で `main` 以外の試し版（preview）を作らない。Vercel の決まりで複数パターンに当たる時は1つでも `true` があればデプロイするので、`"**": false` と `"main": true` で `main` の本番デプロイは残る。

**取り残しの直し（2026-12-30・アイテム520）**: `ignoreCommand` は `scripts/vercel_ignore_build.sh` を呼び、「最後に本番へ載ったコミット」（Vercel が渡す `VERCEL_GIT_PREVIOUS_SHA`）から見てこのフォルダに変更があるかを調べる。配備の上限でこのフォルダの変更が出そびれても、次に枠が空いた時の main の push で一緒に載る（以前は直前のコミットだけを見ていたので、次にこのフォルダを変えるまで残った）。急ぐ時は Vercel の画面で本番デプロイする。

**配備の数（2026-12-30 に数えた）**: 飛ばした配備も上限の数に入る。このフォルダには Vercel のプロジェクトが2つ（`jarvis-dashboard` と `agent-team-builder-demo`）つながっていて、main への push 1回で2件ずつ作られる。同じ `vercel.json` を使うので、片方だけをこのファイルでは止められない。

1. （初回のみ）Vercel にログインし、ルートを `apps/jarvis-dashboard` にして import
2. Environment Variables:
   - `NEXT_PUBLIC_SUPABASE_URL` / `NEXT_PUBLIC_SUPABASE_ANON_KEY`（**jarvis-dashboard**・`sb_publishable_…`）
   - `NEXT_PUBLIC_SITE_URL` = 本番 URL
   - （送信・見直し・聞く）`CURSOR_API_KEY` / 任意 `GEMINI_API_KEY` / `GMAIL_*`。自動利用する経路だけ `ASK_AUTO_ALLOW_GEMINI=1` / `ASK_AUTO_ALLOW_CLOUD=1`
   - （聞く・神大家注入）`SUPABASE_URL` + `SUPABASE_SERVICE_ROLE_KEY`（**kamiooya-qa 読取のみ**。JARVIS_SUPABASE_* とは別）
   - （聞く・OneDrive 注入）`MS_GRAPH_CLIENT_ID` / `MS_GRAPH_REFRESH_TOKEN` / `MS_GRAPH_AUTHORITY=consumers`
   - （聞く・Drive／NotebookLM）`GDRIVE_CLIENT_ID` / `GDRIVE_CLIENT_SECRET` / `GDRIVE_REFRESH_TOKEN` / `GDRIVE_NOTEBOOKLM_FOLDER_ID`
3. Supabase Auth → URL Configuration:
   - Site URL = 本番 URL
   - Redirect URLs に `https://….vercel.app/auth/callback` を追加（ローカルも残す）
4. **jarvis-dashboard** の `JARVIS_SUPABASE_SERVICE_ROLE_KEY` は Mac push 専用（Vercel のブラウザ向けには載せない）。運営 `SUPABASE_SERVICE_ROLE_KEY` は Server Action 読取用のみ Vercel 可

```bash
# CLI がある場合
cd ~/git-repos/apps/jarvis-dashboard
npx vercel --prod
```

## 音声の読み替えの確認（/voice-corrections・2026-12-26・アイテム589）

- `voice_corrections` の proposed を全件1画面に出し、［そう］［印だけ］［違う］を選んでまとめて確定する。KPI の「読み替え辞書の確認待ち」とホームのカードから開く
- ［印だけ］＝confirmed＋real_word（普段も使う言葉。置き換えず印を付ける）。最初は何も選ばれていない。選ばなかった行は確認待ちのまま
- 書き込みは `app/actions/voiceCorrections.ts`（1件ごとに owner_decisions へ1行）。純関数は `lib/voiceCorrections.ts`

## 大佐語録（/taisa-goroku・2026-12-09・アイテム382）

- 大佐（000）が返事に添えたもじり・格言。表は `taisa_quotes`（`supabase/migrations/20261209_taisa_quotes.sql`・service_role のみ）
- 集める: `scripts/jarvis_taisa_goroku.py --push`（AI なし・土曜 07:30 の launchd `launchd/install_taisa_goroku_weekly_launchd.sh`）
- 画面: 週は土〜金・新しい順・`?kind=mojiri|kakugen` で絞る・既定は直近4週（「もっと前」で8週ずつ）。部品は `lib/taisaGoroku.ts`

## KPI（/kpi・2026-12-08・アイテム366）

仕組みが回っているかを数字でまとめて見る入口。1 KPI＝1枚のカード（今の値・目標・前週比・小さな推移・鮮度・定義とデータ元）。目標に届かない物を上に並べ、取れない物は「未接続」、協議中の物は「準備中」と出す（0 と偽らない）。計算は `lib/kpi.ts`（テスト `tests/kpi.test.mjs`）。

- 既存の置き場を読むだけ: owner_decisions・integrity_checks・metrics（agent_weekly_activity・cashflow）・sync_meta.ai_usage_now・voice_corrections・`data/agentTeamChanges.json`
- Mac が写す物（朝の Mac 更新・毎日 12:00 の Zaim CSV 取込みの後）:
  - `scripts/jarvis_zaim_link_kpi.py --push` → sync_meta `kpi_zaim_link`（口座ごとの詳細・ログイン後だけ）＋ metrics `kpi_zaim_link_ok_ratio`（毎日の推移・件数だけ）
  - `scripts/jarvis_kpi_mac_push.py --push` → sync_meta `kpi_mac_sources`（LINE 本文取得率・大きなプロジェクトの進捗・話者判定の迷いの件数）＋ metrics `kpi_line_textual_rate`
  - `scripts/jarvis_kpi_work_flow.py --push` → metrics `kpi_flow_week`（entity=orca／todoist・週頭ごとにイン・アウト（済み／取りやめ）・残数・ボット別）＋ sync_meta `kpi_work_flow`（集計時刻・読めなかった理由）。Orca の自動実行で毎日1回。Todoist の削除は活動ログが7日ほどしか読めないので、非公開の `.jarvis_state/kpi_work_flow_todoist.json`（ID と日時だけ）に貯める
  - `scripts/jarvis_kpi_decision_volume.py --push` → metrics `kpi_decision_ask_day`（entity=orca・日ごとに Orca アイテムでボットが聞いた数・答えた数（ボタン／文／見送り）・答える前に次の問いが出た数・答えるまでの時間・おすすめ通りの数）＋ sync_meta `kpi_decision_volume`（今の待ち・一番古い待ちの日数・30日のおすすめ通りの率（種類別・ボット別））。朝の Mac 更新（`jarvis_morning_mac_refresh.py`）で毎日。KPI タブの「判断の量」（アイテム580）。問い・答えの文は持たない
  - `scripts/jarvis_kpi_todoist_daily.py --push` → metrics `kpi_todoist_day`（entity=todoist・日ごとに残り（全体とプロジェクト別）・新規・完了／削除（本人／松野さんのトークンのスクリプト／Jarvis 分身のトークン別）・期日切れ・30日動きなし）＋ sync_meta `kpi_todoist_daily`。Todoist API v1 の読み取りだけ。過去の残りは activity からさかのぼった「その日の終わり」の値で、朝に見た実数は observed_remaining に残す。今日の行は途中の値（partial）で、推移と「続けて悪化」には入れない。残りの増減＝新規＋戻し−処置（2026-12-29）。朝の Mac 更新で毎日。KPI タブの「Todoist の件数」（アイテム591）。題名などの中身は持たない
  - `scripts/jarvis_kpi_commute_brief.py --push` → metrics `kpi_commute_brief`（entity=ai_hub・日ごとに載せた件数・話した件数・数え方）＋ sync_meta `kpi_commute_brief`（集計時刻・読めなかった理由）。Slack の #ai-hub のブリーフとジュゲムのまとめ、判断ログ commute_voice を読むだけ。まとめが無い日の話した件数は null（0 にしない）。毎回30日分を数え直すので、過去分の入れ直しは要らない。朝の Mac 更新で毎日。KPI タブの「通勤ブリーフ」（アイテム589）。本文・件名は持たない
- Zaim 連携の分母（2026-12-08 改め）: 連携設定ページの全口座 − 既知の連携不可 − Zaim で非表示の口座（`jarvis_zaim_online_accounts.py` が口座設定ページ /accounts の「非表示の口座」を読む。読めない時は「読めない」と出し、予備として非公開ファイルの hidden で外せる） − 松野さんが「解除」と決めた口座。手動のみ・長期停止は決めるまで分母に入れたまま「要判断」。名簿に無い口座は自動で「名簿外」（`jarvis_zaim_bank_sync_check.py` の要約にも件数だけ添える。再接続の自動処理は名簿の口座だけのまま）。決めた区分は Mac の `.jarvis_state/zaim_link_decisions.private.json`（見本 `*.example.json`）
- 大きなプロジェクトは `config/kpi_projects.json` に入口のアイテム番号だけ置く。残り・済みは Orca のアイテムから数える（手で書く台帳は作らない）
- 安定した KPI は `lib/kpi.ts` の `GRADUATED` に入れると「卒業（記録だけ）」へ移る。記録は止めない
- 金額・口座名はコードに書かない。画面はログイン後に Supabase から読む

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private` か GHA Secret。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。

- Supabase … 変数 `NEXT_PUBLIC_SUPABASE_URL`・`NEXT_PUBLIC_SUPABASE_ANON_KEY`・`SUPABASE_URL`・`SUPABASE_SERVICE_ROLE_KEY`（見本 `.env.example`）
- 画面の URL … 変数 `NEXT_PUBLIC_SITE_URL`・`NEXT_PUBLIC_KURASHIFT_URL`・`NEXT_PUBLIC_LOOPWARE_URL`
- 本人・会社の名前 … 変数 `PERSONAL_NAME`・`REPRESENTATIVE_NAME`・`COMPANY_NAME`
- パートナーの連絡先 … 変数 `PARTNER_CONTACTS_PRIVATE_JSON`（実物はリポに置かない）
- OneDrive・Google Drive … `MS_GRAPH_*`・`GDRIVE_*`
- AI チームの一覧・定時・課金の表 … `data/agentTeam.json`・`config/schedule_watch.yaml`・`config/subscriptions.yaml`（作った人の物。相手の物で作り直す）
- まだ変数になっていない所 … `lib/kpiBoards.ts`・`lib/kpiLoad.ts`・`lib/kpi.ts` などの文面に本人の呼び名が多く残る

## 入れる物の一覧

- Node.js と `npm install`（Next.js・React・Supabase の部品は `package.json`）
- Supabase のプロジェクト（表は `supabase/migrations/` を順に当てる）と Vercel のプロジェクト
- 使う機能の分だけ: Slack アプリ（`SLACK_BOT_TOKEN`・`SLACK_SIGNING_SECRET`）・Todoist・Notion・Gemini・Cursor の鍵
- Mac 側のデータ送り: `scripts/jarvis_dashboard_push.py` と `launchd/install_dashboard_push_launchd.sh`
- 手元で動かす: `npm run dev`（3001番）
