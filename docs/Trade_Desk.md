# KURASHIFT（クラシフト）

**暮らしを整え、資産を動かす** — ライフプラン軌道の資産運用HQ。

旧称 Trade Desk。コードパスは当面 `apps/trade-desk`（ポート 3003）。Jarvis ダッシュボードとは**別アプリ**。データは既存 Supabase `jarvis-dashboard`（第3プロジェクトは作らない）。

## やりたいこと（大きな分類・正）

ユーザーが回す本線は次の **3本**。検証もこの順（`docs/KURASHIFT_検証プラン.md`）。

| 分類 | 内容 | 主な画面 |
|---|---|---|
| **① 資産運用** | 全体把握／提案・相談・実行 | ホーム・資産・テーマ・相談 |
| **② 暮らしの計画と税** | ライフプラン更新／確定申告ネタ整理（個人） | ライフプラン・ROI・個人申告 |
| **③ 不動産賃貸経営** | **③-A〜D** 運用／購入検討／物件マスタ／融資パック（4レーン） | 不動産（`/realestate` ほか） |

①の中身（運用で見る記号）:

| 記号 | 内容 | 画面での見え方 |
|---|---|---|
| **①-A** | 全体把握（週次） | 資産・ホーム合計 |
| **①-B** | 提案→相談→承認→実行準備 | テーマ・資金移動・相談 |
| **①-C** | 日常の短い回し方 | ホームに前面表示 |

**運用中の読み方**: アプリ `/guide`（構成ガイド）。サイドバーは **「運用」** グループ（①②③本線の外）。各メニューの役割も同画面。  
③の設計正本: `docs/KURASHIFT_不動産賃貸経営.md`（Phase 0＝プラン登録済み。実装は段階的）。

それ以外:

| 区分 | 扱い |
|---|---|
| 前提（設定・ジョブ worker） | ①の前に一度 |
| 安全境界（未承認の実弾・振替・弥生本登録禁止） | 横断 |
| Lab（平均回帰・立花） | 後回し・本線外 |
| Jarvis ダッシュボード（パートナー等） | **別アプリ** |

## UI 差別化（Jarvis と被せない）

| | Jarvis Dashboard | KURASHIFT |
|---|---|---|
| 役割の印象 | 業務トリアージ・オペレーション | 暮らしと資産の計画スタジオ |
| 地色 | 暖色クリーム | 涼しい紙白・ブルーグレー |
| アクセント | ティール | Tableau 系オレンジ |
| サイドバー | 暗いチャコール | 明るい紙白 |
| 見出し書体 | ゴシック中心 | メイリオ系ゴシック（Noto Sans JP／Meiryo／游ゴシック。明朝なし） |

## いまの段階（2026-08-12）

- 正式名称: **KURASHIFT**
- 正本ライフプラン: `…/Numbers/Documents/Life Plan/260621_松野家FinancePlan.numbers`
- 定型ルーティンは**アプリのボタン → Mac ローカル処理**
- 相談・例外判断は**ローカル Jarvis** → 結果をアプリで閲覧
- 投資運用の定石は固定しない。一般的な提案から始め、相談で改善する
- 個人確定申告（弥生CSV）は本アプリ。法人は税理士委託＋メール／証憑閲覧
- **未承認の実弾・振替・弥生本登録はしない**
- **ログイン情報**: アプリ `/settings` → Mac worker → `.env.jarvis_private`（値は DB に残さない）
- **保険の契約者貸付残高**: 不動産頭金枠の把握用。ソニーは解約返戻と同ページから週次取得。`/portfolio` に表示。**貸付利率（年%）**は `config/liability_rates.yaml` ／ `SONYLIFE_POLICY_LOAN_RATE_PCT` 等（契約ごと・要確認）
- **不動産の正味利率**: 物件利回り − ローン金利。借入残高トラッカー連携後に③で一覧化予定

## 役割分担

| 層 | 役割 |
|---|---|
| **Numbers** | 年次の詳細編集の正本 |
| **KURASHIFT アプリ** | **トップ＝テーマ提案・実行・資産ステータス**。LPはレーン＋年末お知らせ／物件購入時。申告・ジョブ履歴 |
| **Zaim＋zaim_budget_sync** | 月次予算・実績 |
| **Jarvis（ローカル）** | 相談・年次更新代行・一度承認で完走・OTP・弥生登録支援 |
| **Git** | コード／設定の変更履歴（変更履歴UIは作らない） |

## 層構造

| 層 | 役割 | やらないこと |
|---|---|---|
| **LifePlan** | 年次4段階ルーティン・αβγ 20/60/20・計画スナップショット | 運用だけで生活／教育を食う |
| **Core** | インデックス年1RB・SBI NISA クレカ積立月9万固定（上乗せしない）・Bloomo固定・保険（真治＋千景）・既存口座。あかつきGS劣後債5.15%は維持（売らない・これ以上増やさない）。余剰は生活防衛＋物件バッファ → 次物件キープ → Theme | 固定スリーブの無断いじり・既存債券の売却提案・SBI 9万超への追加入金推奨 |
| **Theme** | 大きな流れ・Bloomo動的・立花等。提案→相談→承認→完走 | 日次連射・ログなし・承認後のユーザー待ち |
| **株式ウォッチ** | Theme 衛星の閾値監視（`/stock-watch`）＋発注前プレビュー／対外確認ゲート。売りサインは `trade_positions`（live／paper）の保有・取得単価連動（`--record-fill`）。判断は Todoist **Theme株式**。対象は**東証上場銘柄のみ**（立花e支店は海外株式非対応・恒久。GAFAM等は価格監視のみで watchlist `enabled: false`） | 自動発注・NISAコア・Lab混線・米国個別株の実弾化 |
| **Lab** | 平均回帰の小額実験（旧 Trade Desk 本線） | 利回り本線にしない |

支出目標: **貯蓄20%（α）／生活60%（β）／自己投資・教育20%（γ）**。**δ不動産は成長評価の分母に含めない**。

## ライフプラン（年1〜3回・トップの主戦場ではない）

日常のトップは **Theme 投資の提案・実行** と **他資産ステータスを踏まえた提案**。

ライフプラン更新の入口:

| トリガー | 動き |
|---|---|
| **12月終了後（1〜2月）** | ホームにお知らせ「年間実績が確定したので、当年以降の LP／予算を更新」→ `/lifeplan?mode=annual` |
| **不動産購入時** | ライフプランレーンから「物件購入で計画更新」→ `/lifeplan?mode=re_purchase` |
| **その他** | ローカル Jarvis に相談 → 相談記録へ |

年次ルーティン（モード選択後）:

1. 財務から対象年度の**実績を取り込む**
2. 実績を見ながら**補正し、その年の予算を作る**
3. 予算ベースで**100年ライフプランを更新・チューニング**して固める
4. 固めた予算を**財務（Zaim等）へ反映**する

関連シート（Numbers `260621` → KURASHIFT）:

| Numbers | アプリ |
|---|---|
| キャッシュフロー（表4収入 / 表5支出 / 表8評価・〜100歳） | `/lifeplan` **生涯CF**（閲覧。差分は前回版と比較）／`/lifeplan/analyze` **分析** |
| シングルインカム・表1（月別予算） | `/lifeplan/budget` **予算編成**（過去3〜4年＋当年月別） |
| αβγ・変えにくさ | `/lifeplan/abg` 支出の見方 |

年次更新は予算編成の `?mode=annual`。(a)実績反映 → (b)当年度予算 → (c)生涯CFへ反映 → (d)将来予測の修正と評価。セル直接編集は次フェーズ。書込は当面 Numbers＋Jarvis。

計画スナップショット比較は本命。変更履歴シートUIは不要。

## 一度承認で完走（Theme／資金移動）

1. アプリまたはチャットにプレビュー（何を・いくら・経路・OTP想定）
2. 「これで進めてよいですか？」→ **一度承認**
3. Jarvis が画面操作・最終送信・OTP（SMS=Messages DB／メール=Gmail API）まで完走
4. 生体認証など技術的に取れない壁だけユーザー依頼

## アプリ ↔ Mac ローカル

| 種類 | 入口 | 流れ |
|---|---|---|
| 定型ルーティン | アプリの実行ボタン | `kurashift_jobs` に queued → Mac worker が実行 → 結果・ログ・成果物をアプリ表示 |
| 相談 | ローカル Jarvis | 相談記録を `kurashift_consultations` へ → アプリで閲覧 |
| 個人申告 | アプリ `/tax` ＋Jarvis | CSV生成・検査（**本登録なし**）。法人は証憑＋KPI年次評価 |

許可されたジョブ種別のみ worker が実行する（任意シェルは禁止）。正本: `config/trade_theme_playbook.yaml`。

## 個人確定申告

- **個人のみ**（弥生青色申告用 CSV）。法人の申告作成は税理士。
- 税理士メール＋添付は **法人のみ** Gmail API で取込 → アプリで検索・閲覧（**既定アカウント: admin** `token_livingsupport.json`。切替は `KURASHIFT_TAX_GMAIL_TOKEN`）
- 添付は年度・案件・資料種別と紐づけ、**証憑として再出力**できる
- **年度評価**（`/tax`）: 個人＝暦年／法人＝5月期で推移表。申告結果KPIは `kurashift_tax_year_metrics`（画面登録 or `--upsert-metrics`／`--import-metrics-catalog`）。気配はZaim不動産CFの絶対値で、確定不動産所得（第一表③）との差・差率も表示する
- カタログ正本: 非公開リポ `~/git-repos-private/project-GE-private/config/kurashift_tax_year_metrics.yaml`。公開側は `config/kurashift_tax_year_metrics.example.yaml`（架空）のみ。
- Python と画面補助は `KURASHIFT_TAX_CATALOG`（Python は `--catalog` が優先）→ 非公開リポの既定パス → private-data で復元した `config/kurashift_tax_year_metrics.yaml` の順に読む。環境変数はサーバー専用とし、`NEXT_PUBLIC_` に置かない。`~` も利用可。
- 無い環境では警告して見本を読む。見本は確定値の集計に使わず、取り込みは `--dry-run` だけ許可する。明示したパスの不備・壊れた実データはエラーとして直す。
- 本番画面の通常経路は既存DB。ファイル補助が必要なデプロイでは非公開データを復元し、サーバーから読めるパスを設定する。DB・本番設定は今回変更しない。
- 最新版から実額を除外したが、過去の履歴には残る。履歴の書き換え・強制 push はしない。
- 回帰ログ: `docs/KURASHIFT_Tax_YoY_QAゲート_20260813.md`
- CLI 例（金額は架空。最後の例も試行のみ）:

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
~/selenium_env/venv/bin/python scripts/jarvis_kurashift_tax.py --import-metrics-catalog
~/selenium_env/venv/bin/python scripts/jarvis_kurashift_tax.py --ingest-filed-returns
~/selenium_env/venv/bin/python scripts/jarvis_kurashift_tax.py --upsert-metrics \
  --scope personal --year 2025 --taxable-income 1000000 --income-tax 50000 --refund-or-pay refund --dry-run
```

## テーマ提案（ステージ2）

- ホーム／テーマ画面の「ステータスから提案を生成」→ `theme_propose_from_status`
- 資産スナップ＋リサーチから draft を作成（既存タイトルはスキップ）
- 手動草案は `/api/themes` フォームからも登録可
- **承認の本線**: draft → **相談中へ**（相談メモ自動作成）→ `/themes/[id]` または `/consultations/[id]` で内容確認 →「相談内容を確認して承認」。草案から直接承認（相談スキップ）も可
- Mac worker: `./launchd/install_kurashift_job_worker_launchd.sh`（15分間隔）

## Core 資産網羅（要約）

- Bloomo Web・固定／動的スリーブ（公開 API なし）
- **取得ハブ（2026-08-12 確定）**: **Bloomo → マネーフォワード ME**（実 Chrome セッション・評価の正）。**SBI インデックス → Zaim「SBI 証券」**（サイト直ログインは使わない）。**あかつき → 公式サイト Playwright**（メールOTP。MF連携は不可のため不採用）。証券内訳は `jarvis_securities_holdings.py`（SBI=Zaim／Bloomo=MF）→ Supabase。流動性は `jarvis_liquidity_weekly.py`。ホーム `/` は全体HQ。資金移動は `/money-ops`（承認＋手順アシストまで）。Bloomo→Zaim 週次反映は後段
- **アクサ生命**は保険 Core の本線。特別勘定比率は **IFA石河さん反映の正（参考）**
- ソニー生命・プルデンシャル生命は **真治＋千景** を分けて載せ、**/portfolio で対アクサ差分**を見る
- プルデンシャルは Web 取得せず手登録（`PRUDENTIAL_WEB_FETCH_DISABLE=1`／`PRUDENTIAL_*_VALUE_JPY`）
- 保険の月額・配分％: `config/insurance_allocations.yaml`（正）＋ `.jarvis_state/insurance_allocations_snap.json`（スクレイプ結果）。失敗時は前回 snap を維持
- **後回し**: 比率確認 → 石河さんへ **iMessage** 連絡 → 返信要約と変更／見直しの確認（不足時はメール）。`docs/KURASHIFT_検証プラン.md` B-IFA-1
- 既存: SBIインデックス／持株／あかつき／立花 等
- インデックス **年1リバランス**（現状は国債比率保持なし）

## Lab（旧平均回帰・参考）

過去検証はインデックスに負けやすい結論。Lab として残す。実弾はまだ進めない。

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
~/selenium_env/venv/bin/python scripts/jarvis_trade_backtest.py
~/selenium_env/venv/bin/python scripts/jarvis_kurashift_job_worker.py --dry-run
```

売買ルールの机上検証（株5ルール・USD/JPY・長く持つ道・メガ企業の押し目。e支店の手数料込み・先読みを避ける決まりつき）は `scripts/stock_fx_backtest/README.md`（2026-12-13・アイテム470。読むだけで、お金も DB も定時の設定も動かさない）。

立花口座開設・API鍵（公開鍵認証）の取得手順は `docs/KURASHIFT_立花API_認証設定.md`（APIはv4r10。v4r9は2026-09-27廃止。口座開設済み・認証ID/秘密鍵は未取得）。詳細コマンドは `docs/運用コマンド一覧.md` §7.6。

## 紙の売買の成績表（アイテム433・第0段）

仮想の売買の結果を、松野さんが数字で「実際の売買へ進むか」を判断するための表。`/paper`（Lab）の最上部に出る。AI は呼ばない計算だけ。既存の表（`trade_daily_pnl`／`trade_positions`／`trade_signals`／`trade_prices`／`trade_reviews`）を読むだけで、表の追加・変更はない。

- 7指標（期間・件数／損益（日経平均連動ETF 1321 比）／最大の下げ幅／損益比／規律／答え合わせ14日後／週の振り返り）に🟢🟡🔴⚪。⚪は未集計・未取得（不合格ではない）。
- 合格線は `apps/trade-desk/config/paper_scorecard.json` の1か所。松野さんが決めたらここだけ直す。
- 週の振り返りは、人の記録（`trade_reviews.user_comment` あり、または `payload.review_kind = "paper_weekly"`）だけ数える。資産の週次レビュー行（自動）は数えない。
  - 分母は「振り返りの期限が来た週」（2027-01-01・アイテム589）。週の振り返りは週が明けた土曜に、成績表を書き出した後で行うので、書き出しの日に締まった週はまだ数えない（翌日以降は数える）。
  - `paper:scorecard` は成績表を読む前に、出力フォルダの振り返り（`review_YYYYMMDD.md`）を `trade_reviews` へ1週1行で足す（`payload.review_kind=paper_weekly`・`reviewed_on`。実施の記録だけで本文は写さない。`lib/paperReviewRecord.ts`）。週は土曜〜金曜で、その土曜の前の月曜を `week_start` にする。同じ週の行が表にあれば足さない。`--stdout`・`--from`・`--no-kpi` の時は足さない。
- 土曜の振り返り用の書き出し（売買の表は読み取りだけ・資金や金額は載せない）。書き出しのあと、🟢の数と、7つすべて🟢が続いた週の数を KPI「成績表の🟢」「すべて🟢が続いた週」（`/kpi?b=value` の R3）へ書く。続いた週は、このフォルダにたまった毎週の .json から数えるので消さない。KPI へ書きたくない時は `-- --no-kpi`（`--from`・`--stdout` の時も書かない）:

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
cd apps/trade-desk && npm run paper:scorecard   # ~/.jarvis_reports/paper_scorecard/YYYYMMDD.md と .json
```

- 仮の売買（`trade_risk_state.id='paper'`）の資金は 100万円（2027-01-03 決定・アイテム470。`live` は変更なし）。最初の買い枠は `capital × per_name_pct(0.20) × scale_fracs[0](0.25)` = 5万円。1株も買えない・現金不足・枠満杯で見送った銘柄は、`jarvis_trade_signal.py` の `- 見送り:` ログに銘柄・株価・枠・理由を1行残す。日次記録 `trade_daily_pnl.payload.capital_jpy` にその日の元手を残し、成績表は元手の増減を除いて損益率・最大下げ幅を計算する（変更前後のSQLは `apps/jarvis-dashboard/supabase/migrations/20270115_paper_capital_1m.sql`）。
- 自動発注の設定（`never_auto_live`・`live_api: false`）は変えない。FX の紙は未対応。

## 関連

- playbook: `config/trade_theme_playbook.yaml`
- 戦略ラベル: `config/trade_strategy.yaml`（Lab）
- Theme入力: `config/trade_research_themes.yaml`
- 予算抽出: `215_kamiooya/.../zaim_budget_sync/numbers_budget_extract.py`（正本 `260621`）
- **時点履歴（2026-08-13）**: Life Plan の `.numbers` 版＋ Zaim 年度CSV を Supabase へ集約
  - 取込: `scripts/jarvis_kurashift_history_ingest.py`（年を絞る `--finance --year`。計画は Numbers を開かずに読み、写し・バックアップのファイルは外す）
  - 計画版: `kurashift_lifeplan_versions` / `kurashift_lifeplan_budget_rows` / `kurashift_lifeplan_sheet_dumps`
  - 実績: `kurashift_finance_sources` / `kurashift_finance_transactions` / `kurashift_finance_category_year`
  - 運用: 実績は年次確定後は据え置きで継ぎ足し／計画は翌年以降を毎年見直し（時点比較の正）
  - αβγδ の区分（2027-01-01）: Zaim の明細の印が正。`kurashift_finance_category_year.abg` に入れ、画面はそれを優先する。印が無い時だけ費目名から推測（`scripts/jarvis_kurashift_abg.py` と `apps/trade-desk/lib/abgClassify.ts` は同じ規則）
  - AIコンサルの収入（2027-01-01）: Zaim の「事業収入(AIコンサル)」は不動産ではなく家計の収入の1行。番号は付け直しで変わる（2027-01-02 に 19.5 → 21、保険金が 19.6 → 19.5）ので、番号ではなく名前で見分ける。MQ の AI の売上も同じ（割当表の「19.5」の行は名前で当てる）。画面の行の名前は `apps/trade-desk/lib/aiConsultIncome.ts` の `AI_CONSULT_INCOME_LABEL` だけで決める。支出の 21F は δ のまま
  - 計画の年（2027-01-01）: 月別の値はその版の計画年だけ。過去の年は年計を12等分した値（`versions.metadata.annual_only_years` に年を残す）
- **買い進め OS（2026-08-13）**: Excel 変遷＋千三つファネル＋CF50万 KPI
  - 取込: `scripts/jarvis_kurashift_buy_plan_ingest.py` / `jarvis_kurashift_ops_consult_ingest.py`
  - 画面: `/realestate`（KPI）・`/realestate/deals`（ファネル）
  - 仕様: `docs/KURASHIFT_買い進めJob仕様.md` / `docs/KURASHIFT_CF正規化メモ.md`
- **実務者引き継ぎ（入口）**: `docs/KURASHIFT_実務者引き継ぎ.md`
