# KURASHIFT ③ 不動産賃貸経営

**法人＋個人を合算**して賃貸経営を扱う第3の柱。  
**サブレーンは4本に拡張**（ユーザー方針 2026-08-12 追記）。実装は段階的。本ドキュメントが設計正本。

---

## 位置づけ（3本柱）

| # | 分類 | 内容 | 主な画面 |
|---|---|---|---|
| ① | 資産運用 | 把握／提案・相談・実行 | ホーム・資産・テーマ・**家計B/S**（`/household-bs`） |
| ② | 計画・税 | ライフプラン更新／個人確定申告 | ライフプラン・ROI・個人申告 |
| **③** | **不動産賃貸経営** | **下記 ③-A〜③-D** | **不動産**（`/realestate`）・**MQ会計**（`/mq`） |

既存の **19不動産・δ・`/lifeplan?mode=re_purchase`・`/roi`** は②との接続点。③は**事業としての賃貸経営**に特化する。  
**合算デフォルト**は `/mq`（事業）と `/household-bs`（家計全体）で共通。家計B/Sは MQ の軽量B/Sに家計を足し込まない（画面分離）。**過去年の家賃収入は確定申告PDF（収支内訳の収入金額）が正**（[家計B/S不動産フロー](KURASHIFT_家計BS_不動産フロー.md)）。未申告年は内容確認。月次スナップは MQ月次更新成功時に自動保存され、未保存でも live compose で表示できる。

---

## ③ 内のレーン（分離して設計・実装）

| レーン | 目的 | いつ使う | 画面（案） |
|---|---|---|---|
| **③-A 運用・計画進捗** | **今持っている資産**が、年間計画に対して**現在進行形でどうか**を見る。差分分析・補正 | 日常〜四半期。LP 年次更新とも接続 | `/realestate`（タブ: 運用） |
| **③-B 新規購入検討** | **これから買う物件**を長期プランと実行に分ける | プラン更新／候補が出たとき | `/realestate/buy-plan`（長期）＋ `/realestate/deals`（千三つ） |
| **③-C 保有物件マスタ** | **今所有している物件**の基本情報を一覧。ローン条件は**借入残高トラッカー**を正本として連携 | 資産把握・融資準備の土台 | `/realestate/properties` |
| **③-D 融資提出パック** | 融資時に銀行へ出す**書類一覧表**。必要事項を入力し、**融資向けに出力** | 新規融資・借換え・追加融資のたび | `/realestate/finance-pack` |

**混ぜない**: 運用ダッシュボード／購入案件／物件マスタ／融資パックは画面・データを分離。  
**つなぐ**: ③-B approved → 取得 → ③-C に物件追加 → ③-A 計画へ。③-D は ③-C の物件・ローン・法人情報を参照して自動埋め。

### 年収・号室・評価の置き場（2026-08-16）

| 見たいもの | 正 | 置かない |
|---|---|---|
| **買い物の良し悪し**（表面／実質／CF-ROI／CoC／**返済比率**） | **② `/roi`** | ③に評価表を複製しない |
| **号室・家賃・管理費・キャンペーン・住所・管理会社** | **③-C `/realestate/properties`**（保有マスタ） | ROI に号室表を置かない |
| **いまのCF・計画差・改修・空室の進み** | **③-A `/realestate`** | マスタに進捗バーを置かない |
| **ローン残高・月返済** | 借入残高トラッカー正本 → ③-C 投影 | ROI にローン明細を置かない |

**返済比率** = 年返済 ÷ 年収。目安 **50%前後**（MG会計・中津さん。会話では 50〜60% も言及）。購入時は満室年収、現況は入居中年収。③-A の DSCR（家賃÷返済）は余裕の見方で、複製しない。

**運用中の読み方**: アプリ [`/guide`](https://jarvis-trade-desk.vercel.app/guide)（構成ガイド・サイドバー「運用」）。KPI / Portfolio / Jobs / Focus / B-RATE はレーンではなく画面内見出し。

---

## ③-C 保有物件マスタ — 要件（2026-08-13 更新）

| 項目 | 方針 |
|---|---|
| **対象** | 法人＋個人の**現保有物件**（棟／戸建単位） |
| **基本情報** | 名称・所在地（**郵便番号**付き）・**鍵番号**（Notion 所有物件関係を API 取得。失敗時は YAML）・構造・築年・戸数・取得日・名義（個人／法人）・管理会社 等 |
| **ローン情報** | **借入残高トラッカー**で入力・更新。**KURASHIFT は二重入力しない** |
| **連携方針** | トラッカーを**ローン正本**とし、KURASHIFT は **読取投影**のみ（ジョブ案: `re_sync_loan_tracker`） |
| **URL** | https://loan-tracker-plum.vercel.app/ |
| **Google ログイン** | **estate**（`matsuno.estate@gmail.com`）— Drive に借入データを保存 |
| **既存資産** | `property_units`（号室・家賃・空室）、`config/property_info.yaml`（管理会社・鍵・名義）、`config/kurashift_re_property_master.yaml`（③-C 最小突合）、Numbers `19不動産` |

旧称「本田さんアプリ／本田連携待ち」はこのトラッカーを指す。すり合わせ待ち（名称・URL）は **解消**。残作業は Drive 保存形式の調査と sync 実装。

---

## ③-D 融資提出パック — 要件（2026-08-13 実装）

| 項目 | 方針 |
|---|---|
| **目的** | 物件購入＋**運転資金／フリー／教育**の提出書類を一覧化し、不足確認・メール下書きまで |
| **UI** | `/realestate/finance-pack` — 商品タイプ × 個人／法人 × 銀行／制度。**マイナは共通** |
| **出力** | 不足一覧・メール下書きのコピー（**送信はしない**。outbound-confirm） |
| **データ源** | 借入投影・OneDrive `240_融資/finance_packs/`・`243_カードローン書類` |
| **正本** | `config/kurashift_re_finance_doc_templates.yaml`・`docs/KURASHIFT_融資提出パック.md` |
| **金利比較** | B-RATE-4 合算（残高加重）→ `/realestate`・Discover §B-RATE-4 |

**初期プロファイル**: orix / shiga / meigin / marukei / free_loan_generic / education_generic

---

## ③-A 運用・計画進捗 — 要件

| 段階 | 内容 |
|---|---|
| **計画の立て方** | 不動産の支出・収入**実績**から年間計画を作成（Numbers `19不動産`／表1・表2 と同系） |
| **進捗確認** | 当年計画に対し、**今どこまで来ているか**（YTD 実績 vs YTD 計画） |
| **差分分析** | 科目別・物件別（可能なら）の**ギャップ**を可視化 |
| **補正** | 差分を見て**計画を修正**し、必要なら LP／Zaim 予算へ反映（承認付き） |

**合算**: 画面上部で **個人／法人／合算** を切替。デフォルトは **合算**。

---

## ③-B 新規購入検討 — 要件（詳細は追って）

| 段階 | 内容 |
|---|---|
| **案件単位** | 購入検討ごとに **案件カード**（draft から） |
| **まとめるもの** | CF試算・融資・頭金・LP影響・メモ（フィールドは後日ユーザー指定） |
| **正本候補** | `config/kurashift_re_deal_fields.yaml`（未作成・追って） |
| **取得後** | ③-A の計画・実績に組み込み → `/lifeplan?mode=re_purchase` |

### ③-B 2次調査以降の段階（2026-10-27 実装）

> フェーズ全体の入口・出口・判断基準と「内見GO」の基準（指値ライン）は `docs/KURASHIFT_不動産フェーズ定義.md` を正本とする。

S5 ペルソナ（二次）→ S3 需給（三次・Obsidian `☆Real_Estate_Pick`）の**後**を、案件ドロワーと `/realestate/deals` で管理する。
DB の `status`（info / viewing / offer / loan / purchased）はそのまま、細かい段階は `summary_json` に持つ（migration なし）。正本ロジック: `apps/trade-desk/lib/reDealStages.ts`。

**内見**（`summary_json.viewing`）

| 段階 | 意味 | status |
|---|---|---|
| 内見候補 | S3 判定 GO／HOLD・まだ動いていない | info |
| 内見依頼中 | 仲介へ内見希望を連絡済（送信は本人） | viewing |
| 内見日確定 | 日付入力で自動 | viewing |
| 内見済 | 結果を記録: **買付へ進む**／保留／見送り（見送り→passed） | viewing |

- 一覧: deals 上部の **内見ボード**（日程確定→結果待ち→依頼中→候補 GO→HOLD の順・「次にやること」1行）
- ドロワー: 内見日時・仲介担当・内見チェック（9項目）・**S3 ヒアリング項目への回答欄**・内見メモ・S7 当たり依頼文コピー

**買付〜引渡し**（`summary_json.acquisition`）

| 段階 | status | 担当 |
|---|---|---|
| 買付準備 | offer | S6 買付交渉 |
| 買付提出 | offer | 本人（仲介へ） |
| 買付通過 | offer | 本人 |
| 融資申込 | loan | S7 融資相談 |
| 融資承認 | loan | S7 融資相談 |
| 売買契約 | loan | 部長（契約リーガル） |
| 決済 | loan | 本人＋司法書士（火災保険は部長） |
| 引渡し・運営開始 | purchased | S8 ライフライン／S9 管理会社 → ③-C 登録 |

- 各段階に日付・チェックリスト・Grok 依頼文コピー（S6／S7／部長／S8）。買付価格・融資額・金融機関・メモ
- **送信はしない**（記録と依頼文コピーのみ）。仲介・銀行への送信は従来どおり本人／承認後
- 未実装（次候補）: `[Grok買付]` `[Grok融資]` メールの案件取込、引渡し後の ③-C 自動登録

---

## テーマ連携（両レーン共通）

| レーン | Theme の使い方 |
|---|---|
| ③-A | 大規模修繕・借換え・売却判断など**既存ポートフォリオ**の大きな動き |
| ③-B | **新規取得**そのもの（案件 approved → executing） |

状態: `draft → consulting → approved → executing → reviewed`  
相談・テーマのレーン名: **`realestate`**（サブタグで `operations` / `acquisition` を区別可）。

---

## データモデル（案）

### エンティティ

| 値 | 意味 | 主なソース（案） |
|---|---|---|
| `personal` | 個人の賃貸収支 | Zaim 19.x／δ（既存 `jarvis_kurashift_lifeplan`） |
| `corporate` | 法人（リビングサポート松等） | **正本**: MyKomon／Kneesbee → `kurashift_re_statements` / `gl_lines`（2026-08-30〜）。Zaim は補助 |
| `combined` | 表示用集計 | 個人 Zaim＋法人 statement 列（DB 行ではなくビュー） |

### テーブル（実装済み 2026-08-30）

`kurashift_re_statements` / `kurashift_re_annual_plans` / `kurashift_re_actuals` / `kurashift_re_gl_lines`  
migration: `apps/jarvis-dashboard/supabase/migrations/20260830_kurashift_re_statements_plans_gl.sql`  
画面: `/mq?view=re-pl` · 設計: `docs/KURASHIFT_不動産事業BS_PL_設計_20260824.md`

```sql
-- 年間計画（月次12行 or 科目×月）※便利列＋plan_json
kurashift_re_annual_plans (
  id, fiscal_year, entity, label,
  plan_json,          -- { months: [{month, income, expense, by_category}], totals }
  source,             -- numbers | manual | revised | mykomon
  created_at, notes
)

-- 月次実績（取込 or 手修正）
kurashift_re_actuals (
  id, fiscal_year, month, entity,
  income_jpy, expense_jpy, cf_jpy,
  breakdown_json,     -- Zaim/MyKomon 科目内訳
  source, ingested_at
)

-- 期次確定決算（法人 Kneesbee R8 等）
kurashift_re_statements (
  id, entity, fiscal_year, period_end, source,
  revenue_jpy, pretax_profit_jpy, …, pl_json, bs_json, reconcile_notes
)

-- 総勘定元帳
kurashift_re_gl_lines ( … )

-- 新規物件検討（Phase 3）
kurashift_re_deals (
  id, title, status,  -- draft | reviewing | approved | dropped | acquired
  entity_planned,     -- personal | corporate | both
  summary_json,       -- ユーザー定義フィールドを後から拡張
  linked_theme_id,
  created_at, updated_at
)
```

既存 **`property_units` / `property_occupancy_events`**（空室・入居）は③の**稼働率・家賃収入の説明**に参照。  
既存 **`kurashift_plan_snapshots`** の `re19` メトリクスは②との橋渡し（③の合算には entity 次元を追加）。

---

## 画面構成（2レーン分離）

### ③-A `/realestate`（運用・計画進捗）

```
┌─────────────────────────────────────────┐
│ [運用] [購入検討]  ← タブでレーン切替    │
│ [個人] [法人] [合算]     年度: 2026 ▼   │
├─────────────────────────────────────────┤
│ サマリー: 収入 / 支出 / CF / 計画比 YTD │
│ 進捗バー: 計画に対する YTD（%）         │
├─────────────────────────────────────────┤
│ 差分表: 科目 | 計画YTD | 実績YTD | 差   │
│ [計画を補正する] → ジョブ / Numbers     │
├─────────────────────────────────────────┤
│ 物件別（将来）| 空室状況（property_units）│
└─────────────────────────────────────────┘
```

### ③-C `/realestate/properties`（保有物件マスタ）

```
┌─────────────────────────────────────────┐
│ [運用][購入][物件][融資パック]          │
├─────────────────────────────────────────┤
│ 物件一覧（個人／法人／合算フィルタ）     │
│ 基本情報（住所＋郵便番号・鍵番号） | ローン（借入残高トラッカー連携）| 号室 │
│ [トラッカーから同期]（将来）             │
└─────────────────────────────────────────┘
```

### ③-D `/realestate/finance-pack`（融資提出パック）

```
┌─────────────────────────────────────────┐
│ 案件: ○○銀行 2026-08 追加融資           │
├─────────────────────────────────────────┤
│ 書類一覧表: 書類 | 状態 | 入力 | 出力    │
│ [プレビュー] [融資向け出力]（承認後）    │
└─────────────────────────────────────────┘
```

### ジョブ種別（worker 許可リストに将来追加）

| job_type | 役割 |
|---|---|
| `re_ingest_actuals` | 個人=Zaim、法人=MyKomon等から月次実績取込 |
| `re_build_plan_from_actuals` | 前年度実績ベースで当年計画案生成 |
| `re_compare_plan_actual` | 差分スナップを `kurashift_plan_snapshots` に保存 |
| `re_revise_plan` | 補正後計画を Numbers／DB に書き返し（dry-run 既定） |
| `re_sync_loan_tracker` | 借入残高トラッカーからローン情報を取込（Drive形式調査後） |
| `re_finance_pack_export` | 融資提出パックを生成（dry-run 既定・承認後 export） |

---

## 実装フェーズ

| Phase | レーン | 内容 | 依存 |
|---|---|---|---|
| **0** | 全体 | 3本柱・4レーン方針・ドキュメント・プレースホルダ | — |
| **1** | **③-A** | 個人: Zaim 19 → 年計画 vs YTD 実績・差分 | `lifeplan_ingest_actuals` 拡張 |
| **2** | **③-A** | 法人取込 → 合算ビュー | MyKomon／税理士 CSV 仕様 |
| **3** | **③-A** | 計画補正ジョブ・Numbers 双方向 | 承認フロー |
| **4** | **③-B** | `kurashift_re_deals`＋`/realestate/deals`＋Theme | ユーザーがフィールド定義 |
| **5** | **③-C** | 保有物件マスタ UI＋借入残高トラッカー連携 | URL確定済。Drive形式・sync |
| **6** | **③-D** | 融資書類テンプレ＋入力表＋出力 | ③-C・240_融資・銀行別テンプレ |
| **7** | 全体 | 検証プラン ③ 各レーン | Phase 1〜6 の段階的 |

---

## ② ライフプランとの関係

| 既存 | ③での扱い |
|---|---|
| δ不動産（分母外） | 合算サマリーに含めるが αβγ 分母には含めない（現行維持） |
| `/lifeplan?mode=re_purchase` | 新規取得**後**の LP 更新。③の案件が approved になったらトリガ |
| `/roi` | **買い物評価**（利回り・返済比率・CoC）。号室現況は③-C、運用進捗は③-A |
| Numbers `19不動産` | 計画正本の候補。Phase 3 で読み書き |

---

## 法人データについて（要すり合わせ）

合算の**法人側**は次のいずれか（または併用）を Phase 2 前に決める:

1. **MyKomon** 月次試算表／賃貸科目エクスポート  
2. **税理士** メール添付（既存 `kurashift_tax_evidence` パターンの法人版）  
3. **手入力**（四半期1回など最小運用）

個人側は **Zaim 19.x** が既にパイプにあるため Phase 1 から可能。

---

## MQ実績の PQ＝P×Q（2026-12-06〜）

`/mq` の不動産・実績に、月ごとの「P 平均賃料 × Q 入居戸数 ＝ PQ 賃料収入」表を出す（`apps/trade-desk/lib/mqOccupancy.ts`・`components/MqPqBreakdown.tsx`）。DB 書き込みなし・画面計算。

- **Q**: `property_units` の号室メモ（`payload.status_raw` の「空室 YY/M → 入居 YY/M」）と現況 status。空室月〜入居月の前月を空室、月単位。名義・取得月は物件マスタ。メール由来の `property_occupancy_events` は使わない（ぶれが大きい）。
- **P**: PQ÷Q（入金ベースの平均）。契約賃料の平均（`rent`）は参考で添える。
- 空室記録が何月まで反映済みかを画面に出す。記録が追いつくまでの本人申告は `OWNER_VACANCY_NOTES`（名義単位）に置き、画面に注記する。記録を更新し続ける仕組みは別件（アイテム287）。

## 参照

- 製品: `docs/Trade_Desk.md`
- 検証: `docs/KURASHIFT_検証プラン.md` §③
- Playbook: `config/trade_theme_playbook.yaml` → `real_estate_operations`
- 空室: `property_units`（`docs/運用コマンド一覧.md` 家賃マップ）
- プラン: `~/.cursor/plans/ライフプランhq再整理_c37d6392.plan.md`
