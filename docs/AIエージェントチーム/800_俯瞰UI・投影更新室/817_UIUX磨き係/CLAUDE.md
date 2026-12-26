# UIUX磨き係（817）

**作業を始めたら、まず [`PROGRESS.md`](./PROGRESS.md) を読む**（確定／案／未確認と、人が決めること）。
工程の正本は [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）。直す時は会話で flow.json の差分にする。

- 状態: **運用**（2026-12-25 松野さん決定・アイテム520。図の本人確認は後追いで flow.json の state は draft）
- 作り方: `scripts/agent_scaffold.py` で作ったひな形（2026-12-06）。空欄は「未記入」のまま。推測で埋めない

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/817](https://jarvis-dashboard-amber.vercel.app/agent-team/817)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

## 1. 役割

- やること: 3アプリ（Jarvis ダッシュボード・KURASHIFT・ループウェア）の UI/UX を毎日1テーマずつ磨き、点数の推移を残す（2026-12-08 松野さん決定）。テーマは採点表 `apps/jarvis-dashboard/config/uiux_scorecard.json` の未済の改善ポイントか、まだ磨いていないページ1枚（新しい台帳は作らない）。
- 隊長: ポン隊長（ボット名 800俯瞰UI_ポン隊長。Orca のボット・Claude。2026-12-06 松野さん決定）。工兵は Sonnet（見た目の設計が重い時だけ Opus）。
- 曜日でアプリを決める: 月・木 dashboard／火・金 kurashift／水・土 loopware／日 3アプリの採点し直しと点数の推移。
- 大きい変更（2026-12-25 決定）: **画面3枚以上か新しい部品**。大きい物は Nody /uiux に案を出して**提案だけで止める**（松野さんが選んでから直す）。`jarvis_uiux_817.py size --screens N [--new-part]`
- 1日1テーマ。`today` の候補は 未済の改善ポイント（点の低い軸が先）→ まだ磨いていないページ → 磨いたのが古いページ の順。原則は上から取り、1日で終わらない物は小さく切る。
- 直した後は、触った軸を直した後の画面で採点し直し、`score` で日付つきで残す（理由は `--note`。ページを直した日は `--page` も付ける。付けないとそのページは「未磨き」のまま）。過去の評価は書き換えない。上がっていない時は上がっていないと正直に付ける。
- 工程: [`flow.json`](./flow.json) の 1〜9（毎朝9:00起動→月曜だけ #news（13）と調べ（11）→今日のテーマを1つ選定→大きい物は Nody /uiux に2〜3案→工兵が PR＋PC/スマホの前後画面→隊長が点検・マージ→採点し直しと済み→金12:00 #report→松野さんの指摘を log-fix→直し）と 10（日曜の採点し直し）、11・12・13（下の3項）。金曜の報告（7、週1回のまま）には点数の推移（`trend`）、参考にした事例を1〜3件、取り入れたニュースを載せる。
- 週の初めの調べ（工程11・月曜の朝、選ぶ前）: ①最新の UI/UX の使いやすい事例 ②AI 活用全般 ③松野さんの取り組み（大家業・AI エージェントチーム・DX 講座）に役立つ物を Web 検索で短く調べる。15分・3〜5件まで。今週のテーマに効く物だけを直し方に取り入れ、使った事例を控えて金曜の報告へ回す。検索できなくても止めず、報告に書く。
- #news を読む（工程13・月曜の調べの最初）: 番頭さんが Slack #news に流す直近7日のニュースを `orca slack read` で直接読み、今週のテーマに効く物を拾う。松野さんが付けた :+1: は関心として次の候補に重く数える（:-1: は外す）工程だが、**今は `orca slack read` でリアクションが見えないため、リアクションが読めるようになるまで保留**。Slack が読めない時は「ニュース無し」と扱わず、読めなかったと報告に書いて調べ（11）へ進む。取り入れたニュースは金曜の報告へ。
- 松野さんの提案の受け口（工程12・随時）: 番頭さんの UI/UX ニュースを見た松野さんの「これ良さそう」は、大佐が Orca の札に「UIUX提案」と付けて置く。隊長は朝にその札を読み、次の朝の候補の一番上に置く（その日のアプリでなくても、小さい物は割り込ませてよい）。大きい物はそのアプリの日に回す。
- 道具（AI 不要・`python scripts/jarvis_uiux_week.py …`）:
  - `today --date YYYY-MM-DD`: 今日のアプリとテーマ候補（日曜は `mode=rescore`）
  - `score --app X --axis Y --world N --japan N --note '理由' [--page /path] [--pr URL] [--date]`: 採点し直しを日付つきで追記
  - `mark --app X --axis Y --status done --pr URL`: 改善ポイントに済み
  - `trend [--app X] [--table]`: 日付ごとの点数と平均（金曜の報告に使う）
  - ページ一覧は各アプリの `app/**/page.tsx` から自動で拾う。`pick`（旧・週替わり）は手順では使わない
  - 好み帳は `scripts/jarvis_uiux_loop.py`（context／put／log-fix）
- 採点表は公開リポ。`--note` に取引先名・物件名・金額を書かない。
- 作る前に好み帳 [`uiux_taste.md`](../uiux_taste.md) を読む。確定ルールは松野さんが Nody で「採用」した物だけ。
- やらないこと: 本番データを消す・変える物、課金、対外送信（画面の作りだけ）。公開リポ（PR・コミット）に取引先名・物件名・金額・個人情報・いけともさんのプロンプト原文を書かない。画面の撮影は自分のデータが映るので Slack には貼るが PR には貼らない。
- 止まった時: 工兵が終わらない・チェックが通らない時は次の同じアプリの日に持ち越し、報告に書く（黙らない）。週の枠が厳しい時は小さい1件だけ。Vercel の1日のデプロイ上限があるので、採点表の追記はできれば直しの PR にまとめる。

## 2. 動き出す合図

- [ ] 人が頼む
- [x] 時間（スケジュール）: 毎朝 9:00（Orca 定時）。報告は金 12:00
- [ ] 何かが届いたら: 
- [x] 変化・失敗を見回ったら: 松野さんの指摘（Slack／大佐）→ 小さい物はその日のうちに直す

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | |
| 外部連携（API/MCP） | ○ | Slack #report・#ai-hub、Nody /uiux（loopware） |
| CLI | ○ | scripts/jarvis_uiux_week.py・jarvis_uiux_loop.py、gh（PR） |
| ブラウザ | ○ | 前後の画面の確認（PC とスマホ幅） |

**秘密**: `.env` に置く（値は MD に書かない。env の名前だけ書く）。
**人が確かめる（必須）**: お金・外に出す・消す。

## 4. 報告先（Slack）

| 種別 | 行き先 |
|---|---|
| 週1の報告（金 12:00。直した物・前後の画面・点数の推移・次の候補） | `#ai-hub` の協議スレッド（2026-12-11 の枠組み。障害は `#ops`） |
| 日曜の採点し直しの結果（金 12:00 にまとめて・2026-12-25 決定） | `#report` |
| 要判断・相談 | `#consult` |

## 5. 成果物の置き場

- 依頼・完了条件: [`TASK.md`](./TASK.md)／入力 `input/`／成果 `output/`／検証 `tests/`／設定 `config/`／履歴 `logs/`

## 6. 判断の記録

- 事項・AI の案・本人の選択・本人の述べた理由・対象・今回だけ／次回から・期限／取消／改定・実行の番号。
- 実行前に採用済みの基準を読む。読めなければ「読取失敗」と書き、「基準なし」と混同しない。

## 8b. スクリプト（AI なし）

**作り直さない。** 今日のテーマ・採点・点数の推移は `scripts/jarvis_uiux_week.py`、好み帳と log-fix は `scripts/jarvis_uiux_loop.py`。

```bash
python3 scripts/jarvis_uiux_817.py morning                              # 朝の定時の実行記録を残す
python3 scripts/jarvis_uiux_817.py size --screens 3                     # 大きい変更か
python3 scripts/jarvis_uiux_817.py sunday-report                        # 金曜に #report へ出す日曜分の本文
python3 scripts/jarvis_uiux_817.py run --dry-run [--date YYYY-MM-DD]    # 1日分の流れを書かずに通す
python3 -m unittest scripts/tests/test_uiux_817.py
```

- 書くもの: `~/git-repos/.jarvis_state/817/`（`runs/<run_id>.json`・`latest.json`・`report_draft.txt`）だけ。送信・採点表・Supabase には書かない。
- 日曜は点が変わらなくても `score` で日付つきの記録を残す（無いと金曜の日曜分が「記録なし」になる）。
- 採点表・好み帳・判断ログが読めない時は「基準なし／0件」にしない。

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-12-25 | **運用**（松野さん決定・大佐のおすすめどおり全部）: 大きい変更＝画面3枚以上か新部品（提案で止める）、提案は札「UIUX提案」、朝の実行記録（`morning`）、日曜分は金曜12:00に #report |
| 2026-12-23 | 社員の具体化（アイテム520）: 試運転 `scripts/jarvis_uiux_817.py run --dry-run` とテスト。既存の採点 CLI は作り直さず読むだけ。flow.json に 確定／仮置き／未決 の印と工程14、未決 U6〜U9。§8b |
| 2026-12-08 | 週替わりから毎日1テーマ版へ（曜日でアプリ・触った軸の採点し直し・点数の推移。CLI に today／score／trend。松野さん依頼） |
| 2026-12-06 | 工程11（週の初めの調べ）・12（提案の受け口）・13（#news を読む。:+1: の重み付けは保留）を追加、金曜の報告に参考事例とニュースを追加（松野さん依頼） |
| 2026-12-06 | ひな形を作成（agent_scaffold.py）。設計案（大佐）から役割・工程・CLI を記入。状態は設計中 |

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private` か GHA Secret。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。

- 採点表 … `apps/jarvis-dashboard/config/uiux_scorecard.json`（相手のアプリと画面で作り直す）
- 好みの記録 … [`uiux_taste.md`](../uiux_taste.md)（作った人の好み。相手は空から始める）
- 画面の URL … 変数 `LOOPWARE_URL`
- 報告の曜日と時刻（金 12:00）・大きい変更の線 … 相手の決まりで決め直す
- まだ変数になっていない所 … `scripts/jarvis_uiux_817.py`・`scripts/jarvis_uiux_loop.py` の文面に本人の呼び名が残る

## 入れる物の一覧

- Python（標準ライブラリだけ）と Supabase（`JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`）
- 磨く対象のアプリ（`apps/jarvis-dashboard`・`apps/trade-desk`・`apps/loopware`）と、案を選ぶ画面 Nody の `/uiux`
- PR を作る AI エージェントと、画面を撮れるブラウザ
- 毎朝 9:00 の定時は Orca。Orca が無い環境での代わりは未確認
