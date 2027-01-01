# ポイント・還元ウォッチ係（614）

複数ツール（Claude Code / Cursor / Codex / GenCode / FlowForge 等）から同じフォルダを開いて使う指示書。  
直した運用知見は**このファイルに追記**する（チャットだけの修正にしない）。

ジャンル: **リソース・家計（得る側）**。隣係: **612** は払う側（年会費・課金ガード）／**613** Zaim鮮度。  
出口: `/vpoint`（テイチャン・Vポイント）＋ `/etc`（ETC還元）。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/614](https://jarvis-dashboard-amber.vercel.app/agent-team/614)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge**: ノード未作成。**素案の正は [`flow.md`](./flow.md)**（作り込み後に registry URL を追記）
- ビルダー（組織図）: https://agent-team-builder-teal.vercel.app/s/uksxiDIzE1AEckKH
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図: [`flow.md`](./flow.md)
- Slack 短報正本: `scripts/jarvis_points_rebate_slack_report.py`（`--kind teiki|etc|vpoint|card_benefit`）
- 本線スクリプト:
  - テイチャン: `jarvis_teiki_barai_chance.py` ＋ `launchd/teiki_draw_runner.sh`
  - ETC還元: `jarvis_etc_rebate_fetch.py` ＋ 月次 launchd（20〜26日）
  - Vポイント定例: `jarvis_vpoint_routine.py`（窓C）
  - 年間特典ウォッチ（Olive Infinite／Marriott Bonvoy の2枚だけ）: `jarvis_card_benefit_watch.py`（条件は `config/card_benefit_watch.yaml`、実額は `.jarvis_state/card_benefit_watch.json`）
    - 集計期間は段（tiers）ごと。Bonvoy は無料宿泊＝3/1 起点の1年、プラチナエリート＝暦年（1/1〜12/31。根拠: AMEX の 2026-12-02 の案内メール）
    - Bonvoy の利用額は、取込 index の `csv` パスの CSV を直接読む（index の行は使わない）。支出行は値引き・返金の負の行も含めた純額。「集計に含めない」の行もカード請求なので数える。CSV を読めない時は前回値を残して『失敗』
    - Olive の月次メールの件名は『継続特典条件達成状況のお知らせ』（2026-11 の分から。以前は『各種特典…』で両方を検索）。本文の基準日・利用金額・集計期間を取る。集計期間が設定と違えば寄せ先の推奨は保留
    - Bonvoy の概算から年会費と、その消費税の行（お店が「消費税」で年会費と同じ日・同じカード）を除く。ほかの外税は数える

## 設計ゲート（4点）

| 柱 | 内容 |
|---|---|
| **入口** | Vpass／smile-etc／Vポイント state（`teiki_*` / `etc_monthly` / `vpoint_*`） |
| **確認** | 抽選・還元取得は自動。OTP が取れない時・Wallet・規約未同意・ログイン失敗だけ人（ログイン OTP は全ボット可） |
| **履歴** | Slack `#report` 控え（非公開 `.jarvis_state/points_rebate_reports/`）・各 state・ダッシュ `/vpoint` `/etc` |
| **停止** | 各本線の `*_DISABLE` ／ `JARVIS_POINTS_REBATE_SLACK_REPORT_DISABLE=1` |

## 1. 役割

- **やること（得る側の見える化）**
  1. テイチャン券確認・抽選 → `/vpoint` ＋ Slack
  2. ETC 平日朝夕の還元サマリ取得 → `/etc` ＋ Slack
  3. Vポイント定例（窓C）の要約 → `/vpoint` ＋ Slack
  4. 年間特典ウォッチ（Olive Infinite／Marriott Bonvoy）: 達成率・月あたり必要額・届くペースか → `/vpoint#card-benefit` ＋ Slack 月次短報。**今月どちらに寄せるかの判断材料**（決めるのは松野さん）。過渡期なので2枚だけ（汎用化しない）
- **やらないこと**
  - 年会費・二重課金ガード本体（**612**＝払う側）
  - Zaim 鮮度・費目（**613**）
  - 秘密の再掲・対外送信

## 2. 動き出す合図

- [x] テイチャン: 月・木 10:15／朝取りこぼし
- [x] ETC還元: 毎月 20〜26日 09:30／朝取りこぼし
- [x] Vポイント: 25〜月末 09:40（窓C）／朝取りこぼし
- [x] 人が頼む: 「テイチャン」「ETC還元」「Vポイント定例」

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| CLI | ○ | 上記本線＋ `jarvis_points_rebate_slack_report.py` |
| ブラウザ／CDP | ○ | Mac Chrome 専用プロファイル（終了時 auto-quit） |
| Slack Webhook | ○ | `#report`（失敗時 `#ops`） |

**秘密**: `.env.jarvis_private` の `VPASS_*` / `ETC_*` / `SLACK_WEBHOOK_AI_TEAM_*`。本フォルダに値を書かない。

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 定時・結果 | Slack `#report`（【614 ポイント還元｜…】） |
| 失敗 | Slack `#ops` |
| 人が見る画面 | `/vpoint` · `/etc` |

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
| state | `.jarvis_state/teiki_barai_chance.json` / `etc_monthly.json` / `vpoint_*.json` |
| Mac ログ | `~/Library/Logs/jarvis_teiki/` 等 |
| Slack 控え | 非公開 `.jarvis_state/points_rebate_reports/`（年間特典は `card_benefit_reports/`）。本フォルダ `reports/` の既存分（2026-10〜11 の41件）は旧置き場で、新規は書かない |

## 6. 作業手順

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
# テイチャン（ダッシュ＋Slack）
~/selenium_env/venv/bin/python scripts/jarvis_teiki_barai_chance.py --run --push
# ETC（取得反映＋ダッシュ＋Slack）
~/selenium_env/venv/bin/python scripts/jarvis_etc_rebate_fetch.py --apply --push
# ETC の定例ランナー（launchd と同じ呼び方）。設定の確かめだけ: --check（ログインしない）・使い方: --help
launchd/etc_rebate_monthly_runner.sh --check
# Vポイント定例
~/selenium_env/venv/bin/python scripts/jarvis_vpoint_routine.py --apply --push
# Slack だけ dry-run
~/selenium_env/venv/bin/python scripts/jarvis_points_rebate_slack_report.py --kind etc --from-state --dry-run
```

## 状態

`agents_registry.yaml` の `status` を変えるときは**先にチャットで提案**し、了承後:

```bash
cd ~/git-repos && ~/selenium_env/venv/bin/python scripts/jarvis_agent_team_status_sync.py
```

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-10-17 | 係新設（旧名・テイチャン単体）→ Slack #report |
| 2026-10-17 | **ポイント・還元ウォッチ**に改名・拡大。ETC／Vポイント定例も `#report` 相乗り。612（払う側）と分離 |
| 2026-10-17 | ビルダー組織図に追加（共有 `uksxiDIzE1AEckKH`）。`flow.md` 素案を613型で充填 |
| 2026-10-29 | Vポイント Slack の文面を人の言葉に: 「要Jarvis確認」→「手で確認する項目: N件（一覧は下のページ）」、「窓C定例」→「月末の定例チェック（25日〜末日）」（松野FB） |
| 2026-11-23 | **年間特典ウォッチ**を追加（親: 600 ラコ #25）。Olive は Gmail 月次メール『各種特典条件達成状況』＝**確定値**、Bonvoy は Zaim 取込行＝**概算**（取込日ベースで画面とずれる）。条件の金額は `threshold_status`（確認済み／推定／要確認／未確認）を画面と Slack に必ず併記し、公式で確かめるまで「確認済み」にしない。`/vpoint` に年間特典・Olive 履歴（達成済み＝入会特典／これから＝継続特典）・Vポイントの出口（確認済み／注意／未確認。**Vポイント投資を先頭・大きめ**に出し「元本割れの可能性・判断は松野さん」を注記、その下にPay・請求額充当・景品）。Slack `--kind card_benefit`（dry-run まで。実投稿と launchd は松野さんの了承後。停止は `JARVIS_CARD_BENEFIT_SLACK_REPORT_DISABLE=1`）。実額入りの控えは公開リポの `reports/` でなく state 側 |
| 2026-11-23 | **年間特典の月次自動実行**を追加。毎月28日 09:50（Olive の月次メールが25〜27日ごろ届いたあと）＋朝オープンの取りこぼし（28日以降で今月まだ成功印なし）。本体 `jarvis_card_benefit_monthly.py`（取込 `--refresh` → Slack `--kind card_benefit --from-state`。失敗は `#ops`、成功した月だけ state に印）。Zaim の基準日が `zaim_stale_days`（既定10日）より古いと短報に「Zaim が古い（基準日◯）」。Olive の確定値が `stale_days`（45日）より古い月も「Olive は◯月◯日現在の確定値（古い）」。停止 `JARVIS_CARD_BENEFIT_DISABLE=1` |

### 年間特典の月次 launchd（導入は松野さんの了承後に Mac で）

```bash
cd ~/git-repos
# 設定と依存の確かめだけ（通信・送信・更新なし。足りなければ終了コード 1）
zsh launchd/card_benefit_monthly_runner.sh --check
# 先に投稿なしで確認（取込は行う・Slack は表示のみ）
~/selenium_env/venv/bin/python scripts/jarvis_card_benefit_monthly.py --force --dry-run
# 導入（毎月28日 09:50）
zsh launchd/install_card_benefit_monthly_launchd.sh
# 外す
zsh launchd/uninstall_card_benefit_monthly_launchd.sh
```

- 使い方・設定・要る環境変数の名前: `launchd/card_benefit_monthly_runner.sh` の先頭コメント（見本 `config/card_benefit_monthly_runner.example.env`）。画面・ブラウザは使わない
- ログ: `~/Library/Logs/jarvis_card_benefit/`
- **段ごとの期間（2026-12-08〜）**: state の `bonvoy.zaim.periods` に期間ごとの利用額を持つ（上位の欄はカードの既定の期間）。画面・短報は段ごとに期限・利用額・残り・月あたり必要額・判定を出し、寄せ先は全部の段から選ぶ。期間の集計がまだ無い段は「データ不足（再集計待ち）」で推奨は保留（`--refresh-bonvoy` で直る）
- **年またぎの注意**: Zaim の CSV は暦年ごとの書き出し。1〜2月の無料宿泊（3/1 起点）は前年分が取込データに無いので、数字を出さず「前年分が未取込」・取込は部分成功（error_code `zaim_period_not_covered`）。前年 CSV の合算は未実装
- 停止: `JARVIS_CARD_BENEFIT_DISABLE=1`（短報だけ止める時は `JARVIS_CARD_BENEFIT_SLACK_REPORT_DISABLE=1`）
- 成功印: `.jarvis_state/card_benefit_watch.json` の `last_monthly_run`（月 `YYYY-MM`）。**PR-P0a（2026-11-24〜）**: 全取得元（Olive・Bonvoy）が『成功』かつ保存の読み戻し成功の時だけ付く（Slack の成否とは独立。Slack より先に確定し、投稿失敗でも消えない）。取得元ごとの成否・基準日・error_code は同 state の `sources`、月の進み（取得済み・最後に試した日・短報済みの目印）は `monthly`
- 成功・部分成功・取得待ち・失敗・未確認の5状態。成功以外は月印なし・寄せ先推奨は保留（取れた方の達成率は表示）。失敗は #ops、`jarvis_card_benefit_watch.py --refresh` の終了コードは失敗で 2（state 破損 3・保存の読み戻し不一致 4）
- **Zaim の鮮度**: Bonvoy 行の最新日ではなく『取込CSVの範囲の終了日』（`zaim_csv_weekly.json` の `end_date`＝週次エクスポート成功時／失敗時は最後に成功した日、と取込 index の更新日のうち古い方）で10日判定。Bonvoy 行の最新日は `last_use_date`（最終利用日）として補足表示。Olive の45日基準は変更なし
- 再試行: 28日〜月末の翌朝に1日1回、未成功の取得元だけ。短報は状態が変わった時だけ・投稿だけ失敗したら投稿だけやり直す。保存の読み戻しに失敗したら取得済みデータを `.jarvis_state/card_benefit_watch.pending.json` に残す（自動復元は未実装＝再起動後の扱いは未決）
- `--force` は『28日前でも動かす』だけ（成功済みの取得元は取り直さない）。全部取り直す時は `--all`。launchd の入れ直しは不要（runner は変えていない）。同時起動は排他（`card_benefit_watch.lock`）
| 2026-11-23 | **Bonvoy 概算にアメックスでの Amazon 購入を加算**。Zaim ではこれが「振替（支払元=アメックス、入金先=Amazon）」で入り、zaim_learn のインデックス（支出行のみ）に無く概算が過少だった。インデックスは学習の差分に使うため触らず、614 が index の `csv` パスの CSV を直接読む（`aggregate_zaim_transfers`）。対象は設定 `zaim_transfer_to_include`（入金先キーワード）に合う transfer 行のみ。カード引落（銀行→カード）・残高行は足さない。年会費除外は維持 |
| 2026-11-23 | Bonvoy 概算の振替加算に**警告と件数**を追加（#579 の補強）。足さなかった振替（カード→ウォレット等）の件数 `other_transfer_rows` を state に持ち、画面に「概算（振替含む）: 振替N件を加算・未算入M件」。Zaim CSV を読めない時は黙って過少にせず、画面「振替行は未加算」・短報「Bonvoyの振替は未加算（要再取込）」。短報は「Bonvoyは振替N件を含む概算」（件数のみ）。負の振替（Amazon からの返金）は純額で引く（実データで #578 版と利用額が一致するよう統一） |
| 2026-11-23 | **作業フローを磨き込み（『魂を込める』第1段階・docs のみ）**。`flow.md` を全面改訂し `flow.json`（正本）・`flow.html`（図の確認用）を追加。24工程・判断点8・未確認15。実行時にAIを呼ぶ工程は0。**気づき**: テイチャンのサイトが 10/22 朝からメンテ停止中なのに「確認のみ・券=2枚」と報告し毎朝起動（D4）。Vポイント定例は Tサイト履歴が 9/10 のまま印だけ付く（D6）。年間特典は取込失敗でも月印が付く疑い。いずれも未修正（判断待ち）。FlowForge は触らない（54b） |
| 2026-11-23 | **フロー第2稿（Codex レビュー反映・docs のみ）**。Codex の指摘（誤り6件・優先修正5件）を `flow.md`／`flow.json`／`flow.html` に反映: 『毎日・メンテ開始』を推定・未特定に直す／10/25 の run ログは0バイトで成功の証拠にならない／正常スキップ（新ノード32）と控え（dry-run でも作られる）を分離／全矢印に［現行］［提案］を付与／提案ノード25〜31（取得元別の成否・月印と再試行・基準日判定・保存検証・排他・再開検知・run 結果集約）を追加。判断点は D4→D6→D1/D2→D5→D7/D8→D3 の順。**決定: Slack の短報には実額を載せてよい（松野さん本人宛）／公開リポ（コード・docs・PR・テスト・reports）には実額を書かない**（D9 決定済み）。気づき F7〜F9（mask 指定の確認・ETC 控えに金額が入る・recommend が鮮度を見ない）。コードは未修正 |
| 2026-11-23 | **D6 実装（Vポイント：履歴が古い時は『部分成功』）**。付与サマリの成否を基準日で判定（Tサイト履歴の取得日が対象月の末日以降＝成功／前・不明・監査フォールバック＝部分成功／履歴も行も無い＝失敗）。**月印 last_check_c は成功の時だけ**。部分成功は短報『部分成功（履歴が古い・基準日=…）』（Slack は本人通知なので具体値あり）・asks に『Tサイト取って』。付与サマリ以外の定例は止めない。F3（last_routine_at／asks が PDCA 後に消える）も保存順で修正。`scripts/tests/test_vpoint_grant_quality.py`。取得時期（6a）は決めない（松野さん決定） |
| 2026-11-23 | **D4 実装（テイチャン：メンテ停止中は3日に1回・短報『メンテナンス停止中（最終確認日）』）**。画面本文の『メンテナンス＋停止』で `site_status=maintenance`（再開予定の行を保存・券数と規約は前回値のまま）。停止中は朝の取りこぼし（morning_refresh）も本線 `is_due` も券数>0 では起動せず、3日間隔。再開（通常画面に戻る）を検知したら通常の間隔に戻り、その回の短報に『メンテナンス明けを検知』。停止中の間隔内スキップは Slack に出さない。本線に flock の排他（`.jarvis_state/teiki_barai_chance/run.lock`）。停止スイッチ `*_DISABLE` は不変。`scripts/tests/test_teiki_maintenance.py` |
| 2026-11-28 | **PR-P2（判断ログ・有効基準・障害対応・自動復旧・Markdown 自動生成。第3稿 TASK 工程22〜24・33〜36）**。実行時に AI は呼ばない。保存先は既存の `.jarvis_state/614_watch/`（非公開・gitignore 済み。TASK 4.12 の『既存の非公開領域を優先』）。①**判断ログ**: `jarvis_614_decisions.py`。`decisions.jsonl` に追記専用（decided／revised／revoked）。decision_id・判断事項・AI案・本人の選択（採用／見送り／保留）・**理由は本人の原文のまま（無ければ空のまま・補作しない）**・対象・今回だけ／次回基準・期限（その日の終わりまで）・run_id・incident_id。見送り・保留・今回だけは次回基準にしない。②**有効基準**: 実行前に採用・次回基準・期限内・取消なしだけを取得し、適用 decision_id を run（`runs.jsonl` の `applied_decisions`・`criteria` 工程）に記録。期限切れは適用せず『再判断待ち』（過去の判断は参考表示・以前の基準へ自動で戻らない・推奨だけ停止で数値は表示）。判断ログを読めない時は『基準なし』にせずその系統の推奨だけ保留＋#ops（壊れた行は読み飛ばさない）。**いま接続しているのは年間特典の寄せ先推奨（基準キー `card_benefit.allocation`）だけ**で、判断が1件も登録されない間は従来どおり。他の系統に判断依存の出力を作る時は `CRITERIA_CONSUMERS` と読む側を同じ PR で足す。③**障害対応**: `jarvis_614_incidents.py`。同一障害＝系統＋工程＋障害分類（failed／unverified）＋エラーコード（無ければ no_code）。事前承認の自動対策（`REMEDIES`＝保存だけやり直し `save_retry`・再 push `repush`。抽選の再実行 `draw_retry` は二重抽選の恐れで未承認）だけ実行。**同一障害が連続3回目はその自動対策を実行せず停止**（他の系統は継続・#ops）。自動復旧の成功だけでは連続回数を戻さず、次回その系統・工程の**通常実行が success**の時だけ戻す（スキップ・停止中・dry-run・別系統では戻さない）。停止は回数が戻っても残り、**原因・対策・検証結果の記録と本人の明示承認（`approve-resume`）**でだけ再開（エージェントが自分で承認しない）。接続済みの再試行は保存（`jarvis_614_verified_state`）と再 push（`jarvis_614_display`）。Slack の控え・投稿のやり直しは未接続（台帳で二重投稿を防止）。`incidents.jsonl` に incident_id・run_id・decision_id・事実／原因（確認済み／推定）／対策／検証・失敗した対策も残す。④**ナレッジ**: `jarvis_614_knowledge.py` が `614_watch/knowledge/decisions.md`・`incident-playbook.md` を正本から自動生成（手で直さない・0600）。`--check` で食い違い検出。コマンドは `docs/運用コマンド一覧.md`。**番号**: TASK の工程33〜36 は flow の n35〜n38（n33・n34 は11/25に別の工程で使用済み。対応表は flow.md §4）。**未決・未実装**: エラーコード欠落時の代替識別・主／代替保存先の全面障害の復旧・テイチャン等の判断依存出力。**本番未確認**（実際の判断も障害も未記録）。マージは松野さんの判断。launchd の入れ直しは不要。単体テスト `scripts/tests/test_614_p2.py`（flow.json↔flow.html↔flow.md の整合テストを含む） |
| 2026-12-02 | **Vpass 残高を定例に組み込み＋成功の定義に『取得日が付与予定日以降』（D11・アイテム73）**。①`jarvis_vpoint_routine.py`（Auto A2）が窓Cで今月まだ成功していない時だけ `jarvis_vpass_balance_fetch.py` を子として実行（今日試行済みは再ログインしない・停止 `JARVIS_VPASS_BALANCE_DISABLE=1`・dry-run はログインしない）。**成功＝子が終了コード0 かつ 保存記録の取得日時が今回の実行以降 かつ 基準日・残高が読めて基準日が取得日から2日以内**（exit 0・ファイルがあるだけでは成功にしない。古いファイル・保存なしは『確認不能』、ログイン不可は『失敗』、基準日が古いは『部分成功』）。結果は `vpoint_monthly.json` の `vpass_balance`（状態・理由・取得日時。成功・部分成功だけ基準日・残高・Tサイトとの照合）・chat ブロック・Slack 短報の特記・asks `vpass_balance`・run 記録（系統 `vpass_balance`）へ。付与サマリの成否・月印には影響しない。②`assess_grant_quality` に付与予定日（対象月の翌月 N 日）を追加：基準日が付与予定日より前の履歴は『付与なし』と判定せず部分成功（`pre_grant`・印なし・`condition_grants_ok` は判定しない）。**N=10 は聞き取りの仮値で公式未確認**（U25）。`.env.jarvis_private` の `VPOINT_GRANT_DAY`（1〜28）で変更。未決: Tサイト取得（24日）と Vpass 残高（25日以降）の基準日が違うと『照合せず』になる（U26）。**本番未確認**（実機の Vpass ログインは未実行・初回は 12/25 の窓C）。単体テスト `scripts/tests/test_vpoint_vpass_routine.py`・`test_vpoint_grant_quality.py`。flow は n27・n34・D11・U18・U19・U25・U26 を更新 |
| 2026-12-25 | **Tサイト取得が2回とも10分の時間切れ（12/24）になった件を修正**。蓋を閉じて画面が消えた Mac で、専用プロファイルの Chrome が描画フレームを出さず、上限のない `mouse.wheel` が返ってこなかった。①接続後にフレームを確かめ、出なければ同じプロファイルのまま画面なし（`--headless=new`）で起動し直す ②`wheel` をやめて JS でスクロール ③時間切れの時は残った Chrome を閉じ、最後の段の名前をログに出す（値は出さない） ④`#point-history-tab/` へ移ると行が消えるので移動しない ⑤履歴0行は保存せず失敗（残高だけでは成功にしない）。再ログイン（番号＋OTP）を画面なしで通した実績はまだ無い |
| 2026-12-28 | **Tサイト取得の 🔴 の後に取れたら 🟢 を1回出す（アイテム589）**。12/25 に手で取り直せていたが、🟢 を出す処理が無く /kpi/red の赤が残っていた。`jarvis_vpoint_tsite_scheduled.close_recovered`＝赤の時刻より後に取れた、行のある履歴がある時だけ #ops に1回。毎月24日の取得役と窓Cの定例（`--apply` の時）の両方が呼ぶ。送れなければ次の回で出し直す。launchd の入れ直しは不要。24日の定期の回が直した後の版で通った実績はまだ無い（次は 1/24） |
| 2026-12-02 | **Vpass 残高を24日の Tサイト取得と同じ回に取る（D12）**。`jarvis_vpoint_tsite_scheduled.py` が、Tサイト取得が**成功した直後**に `jarvis_vpass_balance_fetch.py` を1回実行（基準日が同日になり照合が成り立つ）。成功の定義は定例と同じ `assess_fetch`（取得日時が今回以降・基準日が取得日から2日以内）で、Vpass の失敗・古さは Tサイトの成否・終了コードに影響させず #ops にも出さない（理由は `vpoint_tsite_fetch_run.json` の `vpass`）。Tサイトが失敗・認証待ちの日は取らない。窓Cの定例は**今月24日以降に取れた成功記録を採用**（`vpass_balance.adopted_from`・再ログインなし）、無い・古い時だけ従来どおり取り直す。停止 `JARVIS_VPASS_BALANCE_DISABLE=1`（両方に効く）。**launchd の plist・入れ直しは不要**（既存の毎月24日 08:30 ジョブの中身が変わるだけ）。付与予定日の仮値（翌月10日・`VPOINT_GRANT_DAY`）は変更なし。本番未確認（初回は 12/24 08:30）。flow は n33・n34・D12・U26 を更新 |
| 2026-11-25 | **PR-P1（画面照合・Slack 重複防止・#ops 通知・run 集約）**。①**run 集約**: `jarvis_614_runlog.py`。`.jarvis_state/614_watch/runs.jsonl` に run→系統→工程（fetch／save／save_verify／stamp／push／display／slack）を独立に追記（年間特典・ETC・Vポイント定例に組み込み、テイチャンは粗い記録）。dry-run・スキップ・対象外・未確認・部分成功は成功に数えない。保持は詳細180日・月次3年で自動削除なし（`aged_candidates` で候補を見るだけ）。②**画面照合**: `jarvis_614_display.py`。保存済み state から push → 画面が読む行（Supabase `watch_status` の `vpoint`／`etc_mileage`）を読み戻して主な値を照合、不一致は最大1回再 push。読み戻せない時は『未確認』。画面反映の失敗は取得・保存・月印と分離（月印は消さない）。年間特典の月次も保存後に直接 push（F6 解消）。③**Slack**: `jarvis_points_rebate_slack_report.py`。投稿前に控えを保存（失敗は保存だけ1回再試行→なお失敗は投稿を保留）→台帳 `slack_ledger.jsonl`（sent／unknown／sending は再投稿しない）→投稿→結果を控えに追記（追記だけ失敗しても再投稿しない）。Webhook の終了コード: 0=成功／1=届いていない／2=未設定／**4=結果不明**（応答待ちで切れた等）。結果不明は bot token があれば Slack 履歴で送信済みを確認し、無かった時だけ最大1回再試行、確認できなければ再投稿せず #ops。Slack 短報の終了コード 3=控え保存失敗で保留・4=結果不明・5=全体停止中で送らず。④**#ops**: `jarvis_614_ops.py`。系統/工程・原因・次の対応・run_id、同じ障害は同日1回、送れない通知は `614_watch/ops_pending.jsonl` に保存して全体停止OFFの次回起動で再送（最大5回・履歴は消さない）、結果不明の通知は再送しない、緊急ログ `~/Library/Logs/jarvis_614/emergency.log`（主保存先と別の場所）、通知の失敗から通知を作らない。⑤**全体停止**（名称は仮置き）: `JARVIS_614_GLOBAL_STOP=1` または `614_watch/GLOBAL_STOP` ファイル。系統別の停止・`--force`・手動取得でも解除されず、保留通知の再送も止まる。⑥Vポイント定例の同時起動を排他（`vpoint_routine.lock`）。**マージは 11/28 の年間特典の初回の結果を確認した後**。launchd の入れ直しは不要。単体テスト `scripts/tests/test_614_p1.py` ほか |
| 2026-11-24 | **PR-P0b（Vポイントの保存読み戻し・D6 確認テスト・ETC の対象月／取得待ち）**。`jarvis_vpoint_routine.py`: `vpoint_monthly.json` を tmp→置換で保存し、読み戻して last_routine_at／jarvis_asks／routine_split が今回の値か・last_check_c が『今月窓Cで付与サマリが成功した時だけ今月になる』かを照合（不一致は pending に保持・保存だけ1回再試行・#ops・終了コード1・画面 push なし。月印のロジック自体は D6 のまま）。`jarvis_etc_rebate_fetch.py`: 付与前は『取得待ち』（失敗ではない。月印なし・窓内は翌日に再確認・同日は再取得しない・短報は最初の1回だけ・窓最終日の26日まで未付与なら #ops）、技術障害は『失敗』、結果は対象月・付与月・還元額を確かめてから完了扱い、last_check_b は前月利用分の時だけ・last_result_b は新しい月を古い月で上書きしない、保存は読み戻し照合（`etc_wait` を state に追加）。Slack の `--outcome waiting` を追加。**マージは 11/25 09:40 の窓C の後**（Vポイントの挙動が変わるため）。launchd の入れ直しは不要。単体テスト `scripts/tests/test_vpoint_etc_p0b.py` |
| 2026-11-24 | **PR-P0a（年間特典の誤成功防止・第3稿 P0）**。取得元ごとの5状態・月印は取得＋保存の読み戻し成功だけ・推奨停止（F5・F9）・排他と読み戻し付き保存（`jarvis_614_verified_state.py`）。Vポイント・ETC・テイチャンの挙動は変えていない（11/25 09:40 の窓C の前）。本番確認は 11/28 の初回。単体テスト `scripts/tests/test_card_benefit_p0.py` |
| 2026-11-23 | **F8 実装（Slack 控えを非公開側へ）**。`jarvis_points_rebate_slack_report.py` の控えを、公開リポ docs の `reports/` ではなく `.jarvis_state/points_rebate_reports/`（gitignore 済み）へ。ETC・テイチャン・Vポイントとも（年間特典は従来どおり `card_benefit_reports/`）。dry-run の控えは `_dryrun` の別名で『未配信』と明記。本フォルダ `reports/` の既存41件は消していない（うち実額を含むのは ETC の1件・扱いは松野さんに確認）。`scripts/tests/test_points_rebate_report_archive.py` |
| 2026-11-23 | **言葉の訂正（docs のみ）**。『チャッピー』は ChatGPT のチャットモード（松野さんがチャットで作業フローを見ながら確認する）。Codex（Orca の worker）のレビューは任意の別の目（補助）で、チャッピーとの確認の代わりではない。ボットの役目はチャットに持ち込む材料を用意し、結果を受けて直すこと。`flow.md`／`flow.json`／`flow.html` の該当語を直した。 |
| 2026-12-08 | **Bonvoy の集計を修正**。①プラチナエリートの集計期間を暦年に（根拠: AMEX の 2026-12-02 の案内メール）。無料宿泊は 3/1 起点のまま。期間は段ごとに持てる（`tiers[].period`）。②年会費の消費税の行が利用額に入っていたので除外（`zaim_fee_tax`。年会費と同じ日・同じカードで、お店が「消費税」の行だけ）。反映は `jarvis_card_benefit_watch.py --refresh-bonvoy` で再集計してから。単体テスト `scripts/tests/test_card_benefit_periods.py` |
| 2026-12-08 | **年間特典の取込を2件修正**。①Bonvoy は取込 index の行に負の支出行（値引き・返金）が無く過大だったので、CSV の支出行を直接読んで純額で足す（同じ内容の行もまとめない。「集計に含めない」の行は数える）。②Olive の月次メールの件名が『継続特典条件達成状況のお知らせ』に変わり新規0件だったので、新旧の件名を検索し、本文の集計期間も保存。反映は `jarvis_card_benefit_watch.py --refresh` |
| 2026-12-25 | **Vpass 残高の見かけの赤を直す（アイテム589）**。①失敗の理由を種類ごとの終了コードに分けた（1 原因不明・4 アクセス集中・5 認証情報が未設定・6 ログインできていない・7 時間切れ）。以前は1つの理由に「アクセス集中・認証・未設定など」を並べていたので、600室の🔴見張りが語だけを見て1回目から「ログイン切れ（人の操作が必要）」にしていた。人の操作が要らない理由には「ログイン」「認証」を入れない。②例外の型名を理由の末尾に残す（以前は捨てていて原因を追えなかった）。③一時的な失敗（1・4・7・時間切れ）だけ、1時間以上あけて同じ日にもう1回取り直す（朝の取りこぼし → 09:40 の定例。1日2回まで）。ログインできていない・画面が変わった失敗は翌日まで取らない |
| 2027-01-01 | **ETC 月次ランナーを人に渡せる形に（アイテム570）**。`launchd/etc_rebate_monthly_runner.sh`: Python・ログ置き場・秘密の .env の場所を `JARVIS_PYTHON`（→`JARVIS_PYTHON_MAC`）・`JARVIS_ETC_REBATE_LOG_DIR`・`JARVIS_ENV_FILE` で変えられるように（既定は従来どおり。見本 `config/etc_rebate_monthly_runner.example.env`）。本体にも同じ .env の場所を渡す。`--check`（.env・ID/パスワードの有無・Python・playwright と Chromium・本体の `--check-config`。ログインしない）・`--dry-run`（本体の `--dry-run`。ログインはする）・`--help` を追加。ログの最後に `# end exit=<コード>` を必ず残す（以前は失敗時に残らなかった）。.env の読めない行のエラー文（値の切れ端が混ざる）を別ログへ書かないように。画面: 本体は Playwright の Chromium を画面なしで開く（Selenium は使わない）。手元の偽サイトで画面なしの取得が通ることを既存の `HeadlessLocalTests` で確かめた。launchd の入れ直しは不要（plist は引数なしで呼ぶまま）。単体テスト `scripts/tests/test_etc_rebate_monthly_runner.py` |

## Slack は異常の時だけ（2026-12-11 松野さん「報告を減らす枠組み」）

下の古い「定例は #report」の記載より、この節が優先。正常・0件・前回と同じ中身は投稿しない。1投稿5行まで。

- テイチャン・ETC・Vポイント・年間特典の正常な短報（確認のみ・抽選した・取得待ち・部分成功・メンテ停止・スキップ）は投稿しない。控えは `.jarvis_state/points_rebate_reports/`（年間特典は `card_benefit_reports/`）の `*_quiet.md` と `quiet_reports.jsonl`。
- 投稿するのは失敗（`#ops`）だけ。手で1回出したい時は `jarvis_points_rebate_slack_report.py … --force`。

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private` か GHA Secret。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。

- カード・ETC のログイン … `.env.jarvis_private` の `VPASS_ID`・`VPASS_PASSWORD` と `ETC_*`
- 見るカードと特典の条件 … `config/card_benefit_watch.yaml`（作った人の持つカードが前提。相手のカードに直す）
- 相手がこのカード・サービスを使っていなければ、その部分は外す
- ブラウザの専用プロファイル … 相手の Mac で作り、初回は本人がログインする
- 停止 … 変数 `JARVIS_614_GLOBAL_STOP`、項目ごとは `JARVIS_CARD_BENEFIT_DISABLE` など
- まだ変数になっていない所 … `scripts/jarvis_points_rebate_slack_report.py` の文面に本人の呼び名が残る
- launchd のラベル名 … install スクリプトと plist に作った人の名前が入る。相手の名前に直す

## 入れる物の一覧

- Mac の Python 環境（runner の既定は `~/selenium_env/venv/bin/python`）と Playwright・Chrome
- launchd: `launchd/install_teiki_draw_launchd.sh`・`launchd/install_etc_rebate_monthly_launchd.sh`・`launchd/install_vpoint_routine_launchd.sh`・`launchd/install_card_benefit_monthly_launchd.sh`
- GHA（手動の控え）: `.github/workflows/teiki-barai-draw.yml`
- Supabase（`JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`）と Slack の Webhook
