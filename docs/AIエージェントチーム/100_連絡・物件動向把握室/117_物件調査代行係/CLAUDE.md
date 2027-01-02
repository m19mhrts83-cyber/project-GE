# 物件調査代行係

ID: **117**。物件調査を毎日続けるための **調査・代行・担当交代の係**（設計v3・2026-12-06）。状態は **設計中**。第1段（2026-12-06）で **試運転用のプログラム** を作り1回動かした（本番の書き込み・投稿・定時は無し）。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/117](https://jarvis-dashboard-amber.vercel.app/agent-team/117)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_ImDyYxGnAiO8PZyhWPlHJwoY](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_ImDyYxGnAiO8PZyhWPlHJwoY)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_ImDyYxGnAiO8PZyhWPlHJwoY](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_ImDyYxGnAiO8PZyhWPlHJwoY) ／ [閲覧](https://flowforge-259747770348.asia-northeast1.run.app/share/aBOZuCfPWyNipGsD)
- フロー（正）: [`flow.json`](./flow.json)（人が読む写しと経緯は [`flow.md`](./flow.md)）
- 前後の係: [`114 物件一次判定係`](../114_物件一次判定係/CLAUDE.md)（振分）・511（問合せ送信）
- S1 の調査項目の正本: `config/grok_property_report_format.md`

## 1. 役割

- やること: 曜日ごとの基本の担当（ホーク=月金・番頭=水・117=火木土日。松野さん確定 2026-12-06・`config/week_plan.yaml`）で当日の担当を1者だけ確保し、基本の担当が動けない時だけ 117 が代理に入り、公開情報で1日5件まで調べて KURASHIFT deals に保存し、114 へ渡す。週次で振り返って改善を提案する（基準は変えない）
- やらないこと: 送信・問合せ・ログイン・資料請求。基準の自動変更。他者の担当権の解除。114／511 の決まりの変更

## 2. 動き出す合図

定時は Orca の自動化「117 物件調査代行（火木土日 8:00）」（2026-12-06 松野さん了承）。2026-12-08 松野さん決定で本番書き込み（apply）・1日5件。自動化の手順は大佐が直す（`prepare … --mode apply`）。

- [x] 時間: 火木土日 8:00（Orca 自動化）。週次振返りは別の定時（未決）
- [ ] 何かが届いたら: ホークの止まり予告（または 611見張りの自動の振り替え＝agent_handoffs の S1 ホーク→Orca・ホーク不在。ホークの曜日でも代行する。2026-12-12〜）
- [x] 人が頼む: 大佐・松野さん（試運転: `prepare` → 工程05を手で → `finish`）

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○（予定） | 公開情報を読むだけ |
| CLI | ○（試運転） | `scripts/jarvis_property_research_117.py`（既定 `--mode trial` は `~/.jarvis_state/117/` だけ。`--mode apply` は 114 と同じ Supabase 接続で KURASHIFT deals に upsert・台帳 `property_research_117_runs` に1行。本番初回は 2026-12-06 に手動で実施済み。定時は松野さんの確認後） |
| 定時 | ○ | Orca 自動化（火木土日 8:00）。launchd は使わない |
| ログインが要るブラウザ操作 | × | |
| 送信 | × | |

**人が確かめる**: 117が調べた物件（`source=orca`）は114で必ずBにし、松野さんのYesまで送信しない（2026-12-05 松野さん。114側のコードに反映済み 2026-12-05）。Yes/No は114で管理し、117の工程には持たない（v3）。基準の変更は週次振返りの提案を見て松野さんが決める。秘密は MD に書かない。公開リポに物件名・取引先名・金額を書かない。

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 完了・部分成功・失敗・不明 | Slack `#report` |
| B提案・要判断事項 | Slack `#consult` |
| 担当変更・稼働異常 | Slack `#ai-hub` |

## 5. 成果物の置き場

- 依頼・完了条件: [`TASK.md`](./TASK.md)
- 調査結果: 非公開の場所（[`output/README.md`](./output/README.md)）
- 検証: [`tests/checklist.md`](./tests/checklist.md)

## 6. 作業手順

試運転（第1段・2026-12-06）。本番の deals・Slack・定時・114/511 には触らない。結果は「本番なら何をどこへ書いたか」（回の記録の `would_write`）として残る。

```bash
cd ~/git-repos
# 工程00〜04: 起動 → 担当表 → 稼働確認（ai-usage）→ 担当確保（台帳）→ 対象選定
#   dry-run／apply: KURASHIFT deals の未調査の新着から候補を自動で作る（＋手入れの候補）。上限は1日5件（daily_limit）
#   trial（既定）: 手入れの候補ファイルだけ・上限2件（trial_limit）
python3 scripts/jarvis_property_research_117.py prepare --as orca --trigger schedule --mode apply   # 定時
python3 scripts/jarvis_property_research_117.py prepare --as orca --trigger manual --mode dry-run  # 手元の確認（deals を読むだけ）
# 工程05: 依頼ファイル（~/.jarvis_state/117/research/<run_id>.request.json）に沿って公開情報だけを調べ、結果 JSON を書く
#   分からない項目は「不明」＋理由。値には根拠と公開URL。source は orca
# 工程06〜12: 点検 → 取込（試運転ファイル）→ 114 の振分を手元で確認 → 日次報告（保存だけ）→ 担当権返却 → 終了
python3 scripts/jarvis_property_research_117.py finish --run-id <run_id> --research <結果.json>
python3 scripts/jarvis_property_research_117.py weekly   # 工程10（器だけ・担当別の集計）
python3 scripts/jarvis_property_research_117.py status
```

- 置き場（非公開・`~/.jarvis_state/117/`）: `input/candidates.json`（候補）・`research/`（依頼と結果）・`runs/`（回の記録）・`ledger.json`（担当台帳）・`kurashift_deals_trial.jsonl`（取込の代わり）・`reports/`（日次報告の文面）・`daily_log.jsonl`（件数と成否だけ）・`weekly/`
- 候補の自動作成（2026-12-08 松野さん決定・[`候補自動作成_設計案_20261208.md`](./候補自動作成_設計案_20261208.md)）: `config/week_plan.yaml` の `candidate_source`。直近14日・状態が候補／内見・メール取込（admin／estate）・紹介フォーム由来も含む。調べた印（`summary_json` の grok／research_source／research_117、調査欄 grok/web、ホークの同じ指紋、ループウェア依頼、共通の表 `property_research_runs.deals_ref` の直近30日）・問合せ済み・一次ふるい（114 の `inquiry_sieve`）に落ちると分かる物を除き、地域・公開URL・match_score・新しさの順。候補は既存の行（`deal_id`）なので結果は同じ行へ追記。**読めない日は失敗**（正常0件にしない）。止める時は `candidate_source.enabled: false`
- 物件ではないメールは候補にしない（2026-12-10 松野さん決定「取込も候補も直す」）: 自分たちの問合せ依頼の控え（件名 `[KURASHIFT問合せ依頼]`）と、不動産会社の「紹介できる物件はない」返信（否定の言い回しがあり、引用を除いた本文に価格・面積・築年・間取り・利回り・所在地が無い）。判定は `scripts/jarvis_kurashift_mail_not_listing.py`（メール取込 `jarvis_kurashift_property_mail_match.py` も同じ判定で行を作らない）。紹介フォーム由来は外さない。2026-12-29（アイテム749）: 物件を探す依頼の明示的な送信控え・問合せの受付自動返信・業者一覧のまとめも同じ判定で外す。受付に希望予算や引用の物件情報があっても控えとして扱う。物件資料を送る返信、物件の要素がある業者一覧付き紹介、紹介フォーム由来は残す。既存行は変更しない
- 業者の返信は既存の案件へつなぐ（2026-12-28）: メール取込 `jarvis_kurashift_property_mail_match.py` は、指紋・題名＋値段で当たらない時も、同じスレッド（こちらが送った問合せのスレッド）か、返信の形（件名が Re:/Fw: か In-Reply-To あり）で同じ業者のドメイン（既存案件の差出・返信先・送った宛先）・同じ値段・同じ地名の既存案件が1件だけ（業者の受付メールの行なども当たって2件以上なら、問合せを送った案件が1件だけの時）あれば、新しい案件を作らずそこへつなぐ（`duplicate_gmail_ids` に控え、履歴に `note`・`reply_linked`）。つないだ案件の状態・判断は変えない。絞れない・フリーメールの時は今まで通り新しい案件。判定は `scripts/jarvis_kurashift_re_sibling_deals.py`。送信前の止めは 511 の CLAUDE.md の同日の行
- ホークの調査レポートの写し（題名に `[Grok調査]`。自分あてのメールが admin／estate の取込に入ったもの）は調査済みとして候補にしない（2026-12-10 松野さん決定・取込の行は変えない）
- 紹介フォーム由来（`origin=intro_form`）: 紹介文・会員情報は候補に持たせず（題名・所在・価格だけ）、検索語や外部への依頼にも使わない。公開の掲載が見つからなければ「不明」
- 0件・担当外・失敗の日も、apply の回なら台帳 `property_research_117_runs` と共通の表に1行残る
- 担当の決め方: 基本の担当が「止まっている」と判定できた時だけ 117 が代理。分からない時は奪わない。117 自身が動けない日は代行しない（本番なら `#ai-hub` に1行）
- 調べる前に、掲載の URL か番地が無い候補は物件でないとして外し、理由を1行残す。調べた物の報告は1件ずつ「調べた範囲／調べていない範囲／結論」で書く（2027-01-02 松野さん決定・Grok の S1 の型）
- 点検（工程06）は AI を呼ばない。品質係の記録は `scripts/lib/quality_gate.py`（outlet `property_research_check`・観察だけ）
- 書き込みの段（2026-12-06 松野さん決定: 台帳は Supabase・KURASHIFT へは 114 と同じ経路で直接）:
  - `--mode dry-run`（finish に付ける）: 何も書かず、KURASHIFT への upsert と台帳の1行を `DRY_RUN:` 行に出す。回は閉じないので、同じ回をそのまま `--mode apply` で仕上げられる。環境変数があれば照合（insert か update か）のために deals を読むだけ読む
  - `--mode apply`: `kurashift_re_deals` に指紋（property_fingerprint）で upsert（あれば調査結果を追記・無ければ `[117調査]` の行を新規）。列 source は制約に orca が無いので other、調査元 orca は summary_json に持つ（114 が必ず B にする）。台帳 `property_research_117_runs` に run_id で1行（書けなければ `ledger_pending.jsonl` に残し次の apply で書く）
  - 台帳の画面: Jarvis ダッシュボード `/agent-handoffs` の「117 物件調査の台帳」。migration は `apps/jarvis-dashboard/supabase/migrations/20261206_property_research_117_runs.sql`（未適用）
- テスト: `python3 -m unittest scripts/tests/test_property_research_117.py`
- 進み具合: [`PROGRESS.md`](./PROGRESS.md)

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-12-11 | 松野さん了承（12/10）: 候補・内見に残っていた控え28件・紹介なし返信2件を見送りに（行に元の状態と理由の印 `summary_json.not_listing_pass`・戻し方は非公開の控え）。`[Grok調査]` の写しを候補から外す |
| 2026-12-10 | 12/10 の本番初回で候補5件中4件が物件でなかった（問合せ依頼の控え3・紹介なし返信1）→ 取込と候補の両方で外す（松野さん決定）。共通の判定 `jarvis_kurashift_mail_not_listing.py` |
| 2026-12-08 | 実装（松野さん決定: 定時は apply・1日5件・紹介フォーム由来も含める）: 候補の自動作成、上限を試運転2件／dry-run・apply 5件に分けた、読めない日は失敗、共通の表に deals_ref。手元は prepare --mode dry-run まで（本番を読むだけ・候補105件→5件） |
| 2026-12-08 | 設計案だけ: 調べる候補を KURASHIFT deals の未調査の新着から自動で作る案と、他の社員の変更一覧（[`候補自動作成_設計案_20261208.md`](./候補自動作成_設計案_20261208.md)）。コード・定時は未変更 |
| 2026-12-05 | フォルダ作成・初回フロー（11工程・案）・FlowForge 初期登録（松野さん指示） |
| 2026-12-05 | FlowForge の11工程の説明欄に5項目（実行者・入力・保存先・成功失敗条件・報告先）を追記（案・可視化だけ） |
| 2026-12-05 | 決定（source=orca は必ずB）と大佐コメント（点検は月水金・工程2はweekly-usage判定・工程11は別の枝・担当台帳は .jarvis_state・基準はS1と同じ12月版）を反映（案・可視化だけ） |
| 2026-12-06 | 担当の割り振りを変更（松野さん）: 曜日ごとの基本の担当・代理は117だけ・担当別の成果を比べる。`config/week_plan.yaml` |
| 2026-12-06 | 曜日を確定（松野さん）: ホーク=月金・番頭=水・117=火木土日。S1 の定時（月水金）に合わせ、水曜だけ番頭へ |
| 2026-12-06 | 台帳を Supabase に・KURASHIFT へ直接書き込み（松野さん決定）: `--mode trial／dry-run／apply`、migration・画面 `/agent-handoffs` を追加（本番には未適用・未実行） |
| 2026-12-06 | 本番初回（松野さん了承「①②まで・定時は後で」）: migration を本番 Supabase に適用、手動1回を dry-run→apply（run_id `117-20261206-230204-orca-e7e6`・1件 insert・B1・台帳1行）。定時は未登録 |
| 2026-12-06 | 初回で見つかった2点を直した: insert に match_score（S1 と同じ計算）・日次報告の「試運転」表記を段に合わせる。KURASHIFT の一覧に直近14日の候補を足す |
| 2026-12-06 | 第1段: 試運転用プログラム（工程00〜04・06〜09・11・12）、05 は手動、10 は器だけ。試運転1回（2件・正常） |
| 2026-12-06 | 設計v3（チャッピー×松野さん）を flow.json に反映。13工程のまま、主体をプログラム11・AI2、分岐・戻り・次回・非同期（週次）を付けた。flow.md も書き直し（設計だけ・実装なし） |

## 人に渡す時に変える所

書き方の手本: [`docs/人に渡せる作り_書き方の手本_20261212.md`](../../../人に渡せる作り_書き方の手本_20261212.md)。値はここに書かない（本物は `.env.jarvis_private`）。変数の名前は [`config/personal.example.env`](../../../../config/personal.example.env) の「100室」の段。本体は `scripts/jarvis_property_research_117.py`。

- 変数 `JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY` … 相手の KURASHIFT が入った Supabase（114 と同じ接続）。未設定なら `.env.jarvis_private` を読む（`scripts/agent_handoff_log.py` の `load_env`）。値は Secret
- 変数 `JARVIS_117_STATE_DIR` … 非公開の置き場（候補・依頼と結果・回の記録・担当台帳）。未設定なら `~/.jarvis_state/117/`
- 変数 `JARVIS_AI_USAGE_WATCH_STATE` … 611見張りの状態ファイル（ホークの振り替えを `agent_handoffs` で読めない時の予備）。未設定なら `~/.local/state/ai-usage/watch_state.json`
- 変数 `JARVIS_QUALITY_GATE_DIR` … 品質係の記録の置き場（`scripts/lib/quality_gate.py`）。未設定なら `~/.jarvis_state/quality_gate`
- 担当表 `config/week_plan.yaml` … 曜日ごとの基本の担当（ホーク・番頭・117）と件数の上限・候補の取り方（`candidate_source` の `sources` は作った人の Gmail 取込の名前）。相手の担当と取込に合わせて直す。その日だけの交代は `override.json`（置き場の中）
- 調べ方・判定の基準 … `config/grok_property_report_format.md`（調査項目）・`config/kurashift_re_inquiry_auto.yaml`（114 のふるい線）・Supabase の買い基準（`kurashift_buy_plan_versions`／`_criteria`）。相手の基準に差し替える
- 時刻 … 火木土日 8:00（Orca の自動化「117 物件調査代行」）。曜日は `week_plan.yaml` と揃える
- まだ変数になっていない所（渡す前に変数へ出すのが残り）:
  - `ai-usage` の場所 … PATH に無ければ `~/.local/bin/ai-usage` を既定にしている
  - Orca の自動化の手順 … Orca 側にあり、リポには無い（相手の Orca で作り直す）。今の手順の正は Mac の Orca ボットのスキル `~/.orca/bots/001/skills/property-research-117/SKILL.md`。中で Python をホーム直下 `selenium_env/venv/bin/python` に固定している
  - `.env.jarvis_private` の探し先 … リポ直下かホーム直下 `git-repos/` に固定（`scripts/agent_handoff_log.py` の `load_env`）
  - ホークの振り替え判定 … `agent_handoffs` の S1 ホーク→Orca を読む前提。ホーク（Grok）が居ない相手での動きは未確認
- 未確認: 日次報告の Slack 投稿は未実装（今は置き場に保存だけ）。投稿を足したら Webhook の名前をこの節へ足す

## 入れる物の一覧

- Python 3（Mac）。足す物: `supabase`・`pyyaml`（dry-run／apply の時）。trial は標準ライブラリと `pyyaml` だけ
- match_score を付けるには Google の部品も要る（`scripts/jarvis_kurashift_property_mail_match.py` が `google-auth`・`google-api-python-client` を先頭で読む）。無いと列を入れずに黙って進む（エラーにならない）
- Supabase の表: `kurashift_re_deals`・台帳 `property_research_117_runs`（migration `apps/jarvis-dashboard/supabase/migrations/20261206_property_research_117_runs.sql`）・共通の表 `property_research_claims`／`property_research_runs`（migration `20261206_property_research_claims_runs.sql`）・`agent_handoffs`（migration `20261206_agent_handoffs.sql`）・案件の履歴 `kurashift_re_deal_events`
- `ai-usage`（稼働確認に使う。`~/.local/bin/ai-usage` を `scripts/ai_usage_cli.py` へのリンクにする。入れ方は 611 の [`CLAUDE.md`](../../600_リソース・家計室/611_リソース制約要約係/CLAUDE.md)（ai-usage の行））
- Orca と、その自動化「117 物件調査代行（火木土日 8:00・`prepare … --mode apply`）」。Orca が無い環境での代わりは未確認（launchd は使わない決まり）
- 工程05（公開情報の調査）を手で行う AI（今は Orca 上の Claude）。ログインの要るサイト・送信は使わない
- ダッシュボード: `apps/jarvis-dashboard` の `/agent-handoffs`（台帳の画面）
- 動作確認: `python3 scripts/jarvis_property_research_117.py status`・テスト `python3 -m unittest scripts/tests/test_property_research_117.py`

- アイテム749再発調査・判定追加（2026-12-31）: [事実・推測・未確認と検証](./再発調査_20261231.md)。フォーム送信通知・修繕候補の専用印・複数物件通知を共通判定へ。既存行は変更しない。

- 2027-01-02 アイテム749: 入力欄型のフォーム控え・件数なしの配信／マッチング通知を本文でも判定。[調査記録](./再発調査_20270102.md)。配信説明前に具体的な物件要素があれば残す。
