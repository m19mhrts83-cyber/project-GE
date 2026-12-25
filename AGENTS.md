# AGENTS.md

**最初に読む地図**: [`docs/リポジトリ構成_地図_20261108.md`](docs/リポジトリ構成_地図_20261108.md)。どのフォルダが何か、各アプリの公開先と本番への入り方（Vercel の1日100デプロイ上限を含む）、Git の決まりごと（main＝本番、1目的＝1ブランチ＝1PR、マージ後に本番確認して報告）がある。新しいアプリや公開先を足したら、この地図の表も更新する。

## 公開リポに入れない情報（2026-11-14・全エージェント共通）

**このリポ（project-GE）は public で、誰でも読める。** 次のものはコミットしない。置き場は非公開リポ `m19mhrts83-cyber/project-GE-private`（無料・同じ相対パス）。
- 取引先・管理会社・パートナーとのやり取り、契約書、連絡先（担当者名・電話・メール）
- 神大家メンバーの投稿・名前・メール・会員番号、講義の録音・書き起こし、オプチャの参加 QR
- 口座番号・カード・ローン・残高など松野さんのお金の情報、`.jarvis_state/` の実データ（ひな形 `*.example.*` だけ公開）

決まり:
1. 場所の一覧は `config/private_paths.txt`（`.gitignore` にも同じ行）。新しい種類の機微なフォルダを作ったら、そこに足してから使う。非公開リポへ写す（バックアップする）範囲は `config/private_sync_paths.txt` で、写したいなら両方に足す。ブラウザのプロファイル・Cookie・キャッシュは非公開リポにも置かない
2. Mac ではファイルは今の場所のまま。`launchd/main_checkout_sync_runner.sh` が 30 分ごとに `scripts/private_data_sync.py` で非公開リポへ写す（push）・戻す（restore）。スクリプトのパスは変えない。非公開側で PR マージした新しい版は push が Mac へ戻し、両方で変わったものは上書きせず #ai-hub に出す（2026-12-06〜・手順は `docs/運用コマンド一覧.md` の main checkout 追従）
3. Actions で写しが要るときは `.github/actions/private-data`（`secrets.PRIVATE_DATA_DEPLOY_KEY`、読み取り専用）で重ねる。コミットはしない
4. PR と main への push は `Public guard`（`scripts/public_repo_guard.py`）が変更分を見て、非公開の場所・メールアドレス・電話番号・口座番号らしき数字・IP・会員の列を持つ CSV・録音を止める。Mac では `sh scripts/install_git_hooks.sh` でコミット前にも止まる
5. ガードに止められたら、まず非公開リポへ移す。見本や公式窓口など公開してよいものだけ、その行に `public-ok`（理由つき）か `config/public_guard_allow.txt`。迷ったら公開しない
6. GitHub Pages（`docs/` の公開ページ）には HTML と、そこから使う資料だけが出る（`scripts/pages_collect_public.py`）。会員・取引先の情報を HTML に書かない
7. コードが読む宛先などの実値は、ignore 済みの `*.private.json`（private_paths に登録）か環境変数から読み、公開側には `*.example.*` の見本だけ置く。例: Dashboard 連絡先は `partner_contacts.private.json`／Vercel は `PARTNER_CONTACTS_PRIVATE_JSON`（2026-11-21）。人が貼るだけの MD は「非公開側 ○○ を参照」に置き換える

## 神大家運営の新規作業（2026-10-29）

さくらいふ株式会社／神・大家さん倶楽部運営に関する新規の有償作業は、概算工数・安全係数・概算金額を提示し、メールまたはChatworkで運営の承認を得てから着手する。未承認の可能性があれば、AI側から「見積もり・運営承認は済んでいますか」と指摘し、過去実績に基づく見積案を出す。詳細の正本: `docs/神大家運営_新規作業の事前見積もり承認ルール_20261029.md`。

作業中は累計実績＋残工数から完了見込みを更新し、超過・2割以上超過見込みを記録して松野さんへ調整案を出す。詳細は同じ正本の「着手後の工数と超過見込みの記録」。表示先は松野さん個人のJARVIS Dashboardで、運営との共有・運営への開発費請求は前提にしない。

## Mac版LINE は起動しない（2026-12-26・全エージェント共通）

`orca computer launch-app`・`open -a LINE`・画面操作のどれでも、Mac の LINE.app を開かない。ログイン前の画面が開いているだけでも、オプチャの常時監視・朝夕バッチと 111 夜の LINE 取込が、認証の競合を避けるため全部止まる（2026-12-25 に、調べ物で裏から開いたまま残り、丸1日止まった）。
- LINE の中身は、取り込み済みの `5.やり取り.md` と公式の書き出しで読む。添付など無い物は、松野さんに Slack かメールで渡してもらう。
- 開いてしまったら、その場で終了し、`pgrep -f '/Applications/LINE\.app'` が何も返さないのを確かめてから作業を終える。監視は自動で再開する。

## AI使用量とツール選択（2026-10-28）

同じ品質・安全性なら、AI使用量と追加費用が少ない順で進める。原則は、取得済み記録・専用スクリプト → 公式API／コネクタ／MCP／CLI → DOM等を直接読める内蔵ブラウザ／Chrome → スクリーンショット中心のComputer Use → 重いモデル・従量課金。Web作業は内蔵ブラウザを第一候補にするが、構造化経路の方が軽く確実ならそちらを優先する。重い経路へ上げた場合は理由を一言報告する。正本: `docs/AIエージェントチーム/49_共通ルール_AI使用量と入力_20261024.md`。

Orca 上では、着手時に `~/.local/bin/ai-usage` で Claude／Codex／Cursor／Antigravity の残りを見て、余裕のあるエージェントへ `orca orchestration worker-start` で振る（衝突しそうなら子ワークツリー）。軽い作業はアングラ（Antigravity）、実装・レビューはチャッピー（Codex）も使う。誰に振ったかと理由を一言報告する。正本: 同ファイルの R13（2026-11-19）。

ルールとスキルは全エージェントが読める場所に置く（R14）。スキルの正本は `.agents/skills/`（Claude 用リンクは `sh scripts/link_shared_skills.sh`）。`.cursor/rules` は Cursor しか読まないので、Cursor 以外は `docs/AIエージェントチーム/60_ルール共通化_棚卸し_20261119.md` で区分「全員」の行のうち作業テーマに合う `.mdc` を直接読む。

## ツール間の引き継ぎ（2026-10-26）

JARVIS/Claude Code由来の案件をCodexが続行したら、各ターンの最終報告前に `/Users/matsunomasaharu2/git-repos/agent-handoff/` の元担当宛てメモを更新する（Claude Code→`to_MissLemon/`、Cursor→`to_Jarvis/`）。起点はユーザー指定・元会話で確認する。受取側は再開時に現在の案件のpendingを読み、実変更を確認して続行する。詳細の正本: `docs/AIエージェントチーム/51_ローカル受け渡し_20261026.md`。別worktreeでも上記絶対パスを使う。

## 議事録のまとめ方（2026-10-29・全エージェント共通）

Notion に議事録を残すときは、Genspark 等の要約をそのまま貼らず、`docs/AIエージェントチーム/52_議事録のまとめ方_20261029.md` の型で仕上げてから載せる。Notion に残す前の了承と、チャットでの「3行要約＋宿題」は従来どおり。

## 下書きの判断ログ（2026-11-09・全エージェント共通）

運営・パートナー・LINE など、松野さんに見せる返信／報告の下書きは次の順で作る。
1. 書く前に `python scripts/jarvis_draft_decision_log.py context --recipient <宛先>` で採用済みルールと最近の直しを読み、沿っているかを一言添えて見せる。
2. 下書きは `push` で Nody の「下書きを直す」（/drafts）にも置ける。松野さんが箇所（段落タップ・範囲選択・画面中央の段落）ごとに声でダメ出し → その場で1件ずつ判断ログ（owner_decisions・surface=draft_review, action=comment）に残る → 「まとめて直す」で Mac の Cursor（定額。`scripts/jarvis_draft_revise_worker.py`、`launchd/cursor_revise_worker_runner.sh` が45秒ごと）が新しい版を作る → 差分で確認。版ごとの直しも判断ログに残る。従量課金の AI API は使わない。確定後は `pull --id` で受け取る。
3. チャットで直しを受けたときは、版ごとに `log` で記録する。理由が分からない直しは推測で埋めず、`--reason` を省いて質問として残す。
ルールにするかは松野さんが決める（土曜の週次で候補 → Nody の「今週の学び」で採用 → 211 の learned_rules.md）。エージェントが勝手にルール化しない。

## 送信下書きの置き換えはエージェントが行う（2026-11-17・全エージェント共通）

確認済みの文面を各パートナーフォルダの `4.送信下書き.txt` に入れる・置き換えるのはエージェントの仕事。松野さんに「下書きを貼り替えて」と頼まない。
- 文面が確定したら、その場で自分が上書きする（クラウドは device_commit_files、Mac では直接）。
- 自分の環境で書けないときは、松野さんではなく別のエージェント（別スレッド等）に依頼して書かせる。
- 送信そのものは従来どおり、文面を見せて松野さんのOKを取ってから。置き換えは送信ではないので、OK待ちの前に済ませてよい。

## 画面づくりの好み帳（2026-11-14・全エージェント共通）

ジャービスダッシュボード・KURASHIFT・ループウェアの画面（UI/UX）を作る／直すときは、松野さんの好みを判断ログで学ぶループに乗せる。狙いは擦り合わせの往復を減らし、1案目で近いものを出すこと。
1. 作る前に `python scripts/jarvis_uiux_loop.py context --app <dashboard|kurashift|loopware>` で好み帳（`docs/AIエージェントチーム/800_俯瞰UI・投影更新室/uiux_taste.md`）と最近の直しを読み、案を見せるときに「使ったルール番号」を一言添える。
2. 大きな画面変更は2〜3案の画像を `put --image A=a.png …` で Nody の「画面の好み」（/uiux）に置き、松野さんが案ごとに 良い／違う／迷う で選ぶ（uiux_plan）。小さな直しは1案で進めてよい。
3. 作った後の「ここ違う」「これいいね」は1件ずつ `log-fix --work <画面づくりID> --verdict good|wrong|hesitated|comment --what '…'` で残す（uiux_fix。何往復目か・使ったルール）。確定したら最後の1件に `--done`。理由が分からない直しは推測で埋めず `--tags` を省く。
4. 土曜に直しをまとめた好みルール案を最大3件 `put`（stage=review）→ 松野さんが /uiux で採用 → `sync-book` で好み帳へ。ルールにするかは松野さんが決める。効き目（1案目OK率・平均往復回数・ルール命中）は週次まとめに出る。

## Todoist の件名の印（2026-11-10・全エージェント共通）

AI が Todoist にタスクを入れるときは、件名の先頭に印を付ける。松野さんが自分で入れたものとひと目で見分けるため（松野さんのタスクは注意して考えながら進める）。

- `🤖` … AI が自分の判断で入れたもの（監視・メール仕分け・週次まとめなど）
- `🦾依頼` … 松野さんに頼まれて入れたもの（「入れて」と言われた、ボタンを押された、Nody で決めた）
- 印なし … 松野さんが自分で入れたもの。AI は印なしで作らない

スクリプトは `scripts/jarvis_todoist_mark.py`（ダッシュボードは `lib/todoistMark.ts`）を使う。`jarvis_todoist_api.py create-task` は既定で 🤖、頼まれたときは `--requested`。MCP などで直接入れるときも同じ印を手で付ける。件名を書き直すときは今の印を残し、重複確認は印を外して比べる。

## Obsidian / Google Drive Sync（2026-11-10・全エージェント共通）

正本は `docs/AIエージェントチーム/49_共通ルール_AI使用量と入力_20261024.md` の **R11**。

- 書く先は **`~/Documents/500_Obsidian_r1` だけ**（マイドライブの同名フォルダへ直書きしない）
- 書いたら報告前に `scripts/jarvis_obsidian_ogd_retag.py "相対パス.md"`（印なしは iPhone Pull に出ない）
- iPhone に反映されないときは印と Pull を先に確認。iPhone 側の無反応だけで Mac の再認証・token 再発行をしない。新 token を発行した場合は iPhone／Mac の両方を更新する
- `ogd_pull`／`ogd_retag` の API が 500 等で失敗したら成功扱いにせず、反復・token 再発行を止めてエンドポイント／スクリプトを確認。通常確認に Reset は使わない
- Journal 読取前は `scripts/jarvis_obsidian_ogd_pull.py --prefix '01_Journaling/★Journal'`
- 詳細: `.cursor/rules/jarvis-obsidian-gdrive-sync.mdc`

## Cursor Cloud specific instructions

このリポジトリは個人自動化モノレポ（Jarvis）です。クラウドで実際に動かせる「アプリ」は次の4つです。Python スクリプト群（`scripts/`, `215_kamiooya/`, `line_unofficial_poc/` など）は Mac 専用（`/Users/matsunomasaharu2` 等のハードコードパス・launchd・Selenium 前提）で、クラウド環境では動かしません。

### 動かせるアプリと起動方法

| アプリ | 種別 | ポート | 起動 |
|---|---|---|---|
| `apps/kamiooya-qa-web` | Next.js 16 (API サービス) | 3000 | `cd apps/kamiooya-qa-web && npm run dev` |
| `apps/jarvis-dashboard` | Next.js 15 (認証ダッシュボード) | 3001 | 下記の env を渡して `npm run dev` |
| `apps/prompt-share` | Next.js 16 (チャプロ代替プロンプト共有) | 3002 | `cd apps/prompt-share && npm run dev`（本番: https://prompt-share-taupe.vercel.app） |
| `apps/trade-desk` | Next.js 15 (KURASHIFT・ライフプラン／資産HQ) | 3003 | 下記の env を渡して `npm run dev` |
| `apps/loopware` | Next.js 15 (312/313 判断 UI) | 3004 | `cd apps/loopware && npm run dev`（本番: https://jarvis-loopware.vercel.app。ダッシュは外部リンクのみ） |
| `apps/loopware-mini` | 素の Node.js（依存なし。SNS投稿文ミニループウェア） | 3000（`PORT` で変更可） | `cd apps/loopware-mini && npm start`（`.env.local` が必要。キー無しは `LLM_PROVIDER=mock`。手順は同フォルダの `SETUP.md`） |
| ルート静的サイト | 素の HTML/JS（Google Maps） | 8000 | `python3 -m http.server 8000`（`index.html`） |

- Node は v22 系。依存は各アプリで `npm install`（lockfile は `package-lock.json` = npm）。標準コマンドは各 `README.md` 参照。
- ビルド確認: 各アプリで `npm run build`（両方成功します）。

### Lint はリポジトリ未整備（既知）

- どちらのアプリにも ESLint 設定ファイルが無く、`npm run lint` は現状機能しません。
  - `kamiooya-qa-web` は Next.js 16 で `next lint` が廃止され、`lint` を引数扱いしてエラーになります。
  - `jarvis-dashboard` の `next lint` は対話プロンプトで停止します（`devDependencies` に eslint も無い）。
- これは環境ではなくリポジトリ側の未整備です。型チェックは `npm run build`（`tsc`）でカバーされます。

### apps/kamiooya-qa-web（神大家 Q&A）

- コア機能は `data/knowledge.csv` に対する検索＋引用で、**シークレット無しで動きます**（`POST /api/search`, `POST /api/chat`）。
- 注意（データの落とし穴）: コミット済みの `data/knowledge.csv` は先頭に `#` コメント行があり、`lib/knowledge.ts` の `loadKnowledge()` は `#` 行をスキップしないため、そのままでは検索ヒットが 0 件になります。実運用では管理者形式 CSV（`コメントID,投稿日時,投稿者名,投稿者メール,コメント内容,…` のヘッダ）で置き換えます（`data/knowledge.sample.csv` が正しい形式の見本）。ローカル検証時は正しいヘッダの CSV を一時的に置いてください。
- 日本語検索のトークナイザは漢字＋ひらがなが連続すると 1 トークンにまとまります。`/api/search`・`/api/chat` はキーワードを**半角スペース区切り**（例: `原状回復 費用`, `火災保険 保険料`）にするとヒットしやすいです。
- 任意: `OPENAI_API_KEY`（AI 回答）、管理/認証系 API は kamiooya-qa プロジェクトの `SUPABASE_URL` / `SUPABASE_SERVICE_ROLE_KEY`（`JARVIS_SUPABASE_*` とは別プロジェクト）。無くてもコア検索は動作。
- トップ `/` は `/raimo/index.html`（外部 Raimo バックエンド前提の静的バンドル）へリダイレクトし、このリポジトリ内では動きません。自己完結の確認は上記 API を叩くのが確実です。

### apps/jarvis-dashboard（自分用ダッシュボード）

- 起動には `NEXT_PUBLIC_SUPABASE_URL` と `NEXT_PUBLIC_SUPABASE_ANON_KEY`（新形式 `sb_publishable_…`）が必要（`middleware.ts` が全リクエストで `supabase.auth.getUser()` を呼ぶ）。値が空だと `createServerClient` が throw します。
- クラウド Secrets に次が注入済み: `JARVIS_SUPABASE_URL`（このプロジェクトの URL）、`JARVIS_SUPABASE_SERVICE_ROLE_KEY`（サーバー専用）、`NEXT_PUBLIC_SUPABASE_ANON_KEY`（publishable `sb_publishable_…`）。**service_role キーを `NEXT_PUBLIC_` に載せない**こと（`jarvis-supabase-free-one-project.mdc` 参照）。
- dev 起動（注入済み env を利用。`NEXT_PUBLIC_SUPABASE_ANON_KEY` はそのまま、URL は `JARVIS_SUPABASE_URL` を割当）:
  `NEXT_PUBLIC_SUPABASE_URL="$JARVIS_SUPABASE_URL" NEXT_PUBLIC_SITE_URL="http://localhost:3001" npm run dev`
  → `GET /` は 307 で `/login` にリダイレクト、ログイン後は `/` に認証済みダッシュボードが表示されます。
- ログイン検証（Secrets にアカウントが無い場合）: service_role で使い捨てユーザーを作り、検証後に削除する。作成は `POST $JARVIS_SUPABASE_URL/auth/v1/admin/users`（`{"email":…,"password":…,"email_confirm":true}`、apikey/Authorization=service_role）、ログイン確認は `POST /auth/v1/token?grant_type=password`（apikey=anon）、削除は `DELETE /auth/v1/admin/users/{id}`。自分用DBへの書き込みなので検証後は必ず削除する。
- `.env.local` は `.gitignore` 済み（ルート `.env.*`）。秘密はコミットしないこと。

### apps/trade-desk（KURASHIFT）

- 起動（注入済み env を利用）:
  `NEXT_PUBLIC_SUPABASE_URL="$JARVIS_SUPABASE_URL" NEXT_PUBLIC_SITE_URL="http://localhost:3003" npm run dev`
- ③-C 保有マスタの鍵番号ライブ取得には `NOTION_API_TOKEN`（Jarvis ダッシュボードと同じ Internal Integration）。鍵番号は公開リポに書かない。未設定・失敗時、画面は「取得できません」と出す。
- Cloud Secrets と Vercel プロジェクト `jarvis-trade-desk` の両方に入れる。対象 DB「DB_物件情報」（所有物件関係）を Integration の「接続」で共有すること。トークンの値はチャットに出さない。

### ルート静的サイト（不動産賃貸管理会社検索）

- `python3 -m http.server 8000` で配信。地図検索の実行にはブラウザで Google Maps API キー入力が必要（キー無しでも UI シェルは表示）。
