# DX互助会 資料（GitHub Pages 用）

この `docs` フォルダは **GitHub Pages** で公開されています。  
HTML 資料を外部から閲覧・Notion でリンク共有するために使います。

- **トップページ**（`index.html`）: 第1回・第2回・第3回…と分岐する一覧。第1回は外部サイト（dx-slides）、第2回は `2kai.html`（3本のスライド）、第3回は準備中。
- **メンバー案内（LINEノート用）**: `DX互助会_メンバー案内_LINEノート.md` — Notion入口＋いま共有・活用中のリンクのみ（新メンバー＋リマインド兼用）。
- **第2回・cute版スライド例**: `Obsidian紹介_DX互助会向け_cute.html` + 共通スタイル `css/slides-cute.css` + イラスト `assets/dx_obsidian_cute/*.svg`。正本の表は `_drafts/slides_outline_obsidian_cute.md`。
- **NotebookLM（MCP・ソース手順）**: `N1_NotebookLM/` — インストール・Cursor連携・ソース化のメモ。Cursor では `@docs/N1_NotebookLM` で参照。
- **神・大家さん倶楽部**: `260308_目黒さん面談_打ち合わせ用.html` — 目黒さん面談用の打ち合わせ資料（AI活用・法人サポートの選択肢など）。共有用に同じURLで公開可能。
- **神・大家さん倶楽部（採点ツール）**: `saiten_trial_and_production_flow.html` — 成果報告 AI 採点ツールの試行・本番運用の流れ（目黒さん向け）。画像は `採点自動化/image/` を参照。
- **神大家さんクラブのAI推進相談**: `kamiooya-ai.html` — 入口（提案ストック／第1回／第2回／第3回のリンク）。各回は `kamiooya-ai-stock.html`・`kamiooya-ai-01.html`〜`-03.html`、資料は `assets/kamiooya-ai/2026-06|07|10/`。回が増えたら `kamiooya-ai-0N.html` を足し、入口にリンクを1つ追加する。会員名簿データ活用の提案は第3回へ移動（2026-10-26、自分の理解用から外した）。DX互助会トップ（`index.html`）と相互リンク。
- **今後の運用**: 第3回の資料ができたら、トップの「第3回」をリンクに差し替え、必要なら `3kai.html` を作成して同様にまとめる。

## 公開 URL（例）

第3回の掲載順は（1）当日資料、（2）会員名簿データ活用、（3）周辺マップ提案、（4）本多さん作成事例。最後は作成例PDF→作り方HTMLの順に原本へ案内し、Canva仕上げ／プロンプトでAI仕上げの2案とのつながりを説明する。本多さん原本は2026-10-18のP820受信添付からコピー（2026-10-26追記）。

第3回ページ末尾にQ&AチャットボットとPrompt Shareの実機リンクを掲載。Prompt Shareはチャプロ非依存、ソースコード提供可能、AIによる修正支援と確認・テスト、運用手順・アカウント管理の引き継ぎで継続する方針を説明（2026-10-26追記）。

- **リポジトリ**: `https://github.com/m19mhrts83-cyber/project-GE`
- **資料一覧（トップ）**: `https://m19mhrts83-cyber.github.io/project-GE/docs/`（※ ルート公開の場合は `/docs/` が必要）
- 各スライドは一覧ページのリンクから開けます。

### 目黒さん向け資料の直接URL（共有用）

- **神大家AI推進相談（入口）**: `https://m19mhrts83-cyber.github.io/project-GE/docs/kamiooya-ai.html`
- **第3回（2026-10-28）**: `https://m19mhrts83-cyber.github.io/project-GE/docs/kamiooya-ai-03.html`
- (1) AI活用のご提案: `https://m19mhrts83-cyber.github.io/project-GE/docs/assets/kamiooya-ai/2026-06/01-ai-proposal.pdf`
- (2) 相談内容サマリー: `https://m19mhrts83-cyber.github.io/project-GE/docs/assets/kamiooya-ai/2026-06/02-consultation-summary.png`
- (3) 採点ツール説明（V1.0）: `https://m19mhrts83-cyber.github.io/project-GE/docs/assets/kamiooya-ai/2026-06/03-scoring-tool-guide.pdf`（2026-06-27 更新）
- 打ち合わせ資料（3月）: `https://m19mhrts83-cyber.github.io/project-GE/docs/260308_目黒さん面談_打ち合わせ用.html`
- **試行・本番運用の流れ（採点ツール）**: `https://m19mhrts83-cyber.github.io/project-GE/docs/saiten_trial_and_production_flow.html`

※ (4) 詳細版 PDF は Web 非公開。OneDrive `AI活用相談/2026.6月/` に手持ち保管し、必要時に手動共有。

## GitHub Pages の有効化（初回のみ）

1. GitHub でリポジトリ **project-GE** を開く
2. **Settings** → 左メニュー **Pages**
3. **Build and deployment** の **Source** で **Deploy from a branch** を選択
4. **Branch**: `main`、**Folder**: `/docs` を選び **Save**
5. 数分後、上記の URL でアクセスできるようになります。

## 資料の更新手順

1. Google Drive の共有ドライブ「東海DX互助会 メンバー共有」内の HTML を編集
2. 更新した HTML を **git-repos/docs**（リポジトリルートの `docs`）にコピー
3. `git add docs/` → `git commit` → `git push origin main`
4. GitHub Pages は自動で再デプロイされます（1〜2分程度）。

## Notion で共有するとき

- 共有用リンク: **https://m19mhrts83-cyber.github.io/project-GE/**
- Notion のページに上記 URL を貼ると、メンバーがブラウザで資料一覧を開けます。
