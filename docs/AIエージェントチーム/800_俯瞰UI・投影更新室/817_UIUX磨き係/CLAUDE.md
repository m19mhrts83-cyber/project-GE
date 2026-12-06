# UIUX磨き係（817）— 下書き

**作業を始めたら、まず [`PROGRESS.md`](./PROGRESS.md) を読む**（確定／案／未確認と、人が決めること）。
工程の正本は [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）。直す時は会話で flow.json の差分にする。

- 状態: 下書き（flow.json は state=draft。確定は人が見てから）
- 作り方: `scripts/agent_scaffold.py` で作ったひな形（2026-12-06）。空欄は「未記入」のまま。推測で埋めない

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/817](https://jarvis-dashboard-amber.vercel.app/agent-team/817)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

## 1. 役割

- やること: 3アプリ（Jarvis ダッシュボード・KURASHIFT・ループウェア）の UI/UX を週替わりで磨く。直す物は採点表 `apps/jarvis-dashboard/config/uiux_scorecard.json` の「項目別の改善ポイント」から選ぶ（新しい台帳は作らない）。
- 隊長: ポン隊長（ボット名 800俯瞰UI_ポン隊長。Orca のボット・Claude。2026-12-06 松野さん決定）。工兵は Sonnet（見た目の設計が重い時だけ Opus）。
- 週替わり: 第1週 dashboard／第2週 kurashift／第3週 loopware／第4・5週 3アプリの採点し直し＋好み帳のルール案。週は月曜始まりで、1日を含む週が第1週。**2026-12-07 の初回だけダッシュボードから**（大佐の仮決め・松野さん確認待ち）。
- 工程: [`flow.json`](./flow.json) の 1〜9（月9:00起動→選定→大きい物は Nody /uiux に2〜3案→工兵が PR＋PC/スマホの前後画面→隊長が点検・マージ→採点表に済み→金12:00 #report→松野さんの指摘を log-fix→同じ週の直し）と 10（第4・5週の採点し直し）。
- 道具（AI 不要）: `python scripts/jarvis_uiux_week.py pick --date YYYY-MM-DD`（今週のアプリと未済の改善ポイント）／`mark --app X --axis Y --status done --pr URL`（採点表に済み）。好み帳は `scripts/jarvis_uiux_loop.py`（context／put／log-fix）。
- 作る前に好み帳 [`uiux_taste.md`](../uiux_taste.md) を読む。確定ルールは松野さんが Nody で「採用」した物だけ。
- やらないこと: 本番データを消す・変える物、課金、対外送信（画面の作りだけ）。公開リポ（PR・コミット）に取引先名・物件名・金額・個人情報・いけともさんのプロンプト原文を書かない。画面の撮影は自分のデータが映るので Slack には貼るが PR には貼らない。
- 止まった時: 工兵が終わらない・チェックが通らない時は翌週に持ち越し、報告に書く（黙らない）。週の枠が厳しい週は小さい1件だけ。

## 2. 動き出す合図

- [ ] 人が頼む
- [x] 時間（スケジュール）: 月 9:00（Orca 定時・未作成）。報告は金 12:00
- [ ] 何かが届いたら: 
- [x] 変化・失敗を見回ったら: 松野さんの指摘（Slack／大佐）→ 同じ週のうちに直す

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | |
| 外部連携（API/MCP） | ○ | Slack #report、Nody /uiux（loopware） |
| CLI | ○ | scripts/jarvis_uiux_week.py・jarvis_uiux_loop.py、gh（PR） |
| ブラウザ | ○ | 前後の画面の確認（PC とスマホ幅） |

**秘密**: `.env` に置く（値は MD に書かない。env の名前だけ書く）。
**人が確かめる（必須）**: お金・外に出す・消す。

## 4. 報告先（Slack）

| 種別 | 行き先 |
|---|---|
| 週1の報告（金 12:00。直した物・前後の画面・次の候補。詳しくはスレッド） | `#report`（障害は `#ops`） |
| 要判断・相談 | `#consult` |

## 5. 成果物の置き場

- 依頼・完了条件: [`TASK.md`](./TASK.md)／入力 `input/`／成果 `output/`／検証 `tests/`／設定 `config/`／履歴 `logs/`

## 6. 判断の記録

- 事項・AI の案・本人の選択・本人の述べた理由・対象・今回だけ／次回から・期限／取消／改定・実行の番号。
- 実行前に採用済みの基準を読む。読めなければ「読取失敗」と書き、「基準なし」と混同しない。

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-12-06 | ひな形を作成（agent_scaffold.py）。設計案（大佐）から役割・工程・CLI を記入。状態は設計中 |
