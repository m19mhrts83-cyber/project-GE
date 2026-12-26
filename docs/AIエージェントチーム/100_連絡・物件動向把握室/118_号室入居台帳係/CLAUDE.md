# 号室入居台帳係（118）

**作業を始めたら、まず [`PROGRESS.md`](./PROGRESS.md) を読む**（確定／案／未確認と、人が決めること）。
工程の正本は [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）。直す時は会話で flow.json の差分にする。

- 状態: **設計中**（registry）。判断事項は松野さん了承済み（2026-12-06）・図の確認は後追い
- 作り方: `scripts/agent_scaffold.py` のひな形（2026-12-06）に、提案 [`../提案_号室入居台帳の更新_20261206.md`](../提案_号室入居台帳の更新_20261206.md) の決定を入れた
- 前後の係: [`111 パートナー連絡整理係`](../111_パートナー連絡整理係/CLAUDE.md)（やり取りと添付を毎日取り込む。118 はその結果を読む）

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/118](https://jarvis-dashboard-amber.vercel.app/agent-team/118)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

## 1. 役割

- やること: 毎月の送金明細（PDF・紙明細の写真）の部屋行で号室の入居・空室を確定し、`property_units` を更新する。やり取りは予兆として読む。食い違いだけ松野さんの確認ボタンに回す。変化があった時だけ `#report`
- やらないこと: 管理会社への依頼・送信（PDF をくれない社は写真のまま）。号室の追加・削除。家賃条件の変更（家賃マップ・号室メモの係の仕事）。5〜8月の古い events の削除（了承後）
- 決まり（2026-12-06 松野さん）:
  1. 月の正は送金明細。やり取りは予兆で、status は変えない
  2. 退去月は入居扱い、翌月から空室（退去日を過ぎたら空室）
  3. 明細が空欄だけ（退去の記載・予兆なし）は自動で空室にしない → 確認ボタン
  4. 明細が2か月より古い号室は変えない

## 2. 動き出す合図

- [x] 時間: 毎日 12:30（Mac launchd `com.matsunoma.jarvis.dashboard-push` → `scripts/jarvis_dashboard_push.py` の中で、メール予兆 → 118 の順に実行）
- [x] 何かが届いたら: 新しい明細 PDF は 111 の取込で Stock に入り、次の 12:30 で読まれる
- [x] 家賃入金照合（隣の仕事）: 毎月3日・15日 10:20（Mac launchd `com.matsunoma.jarvis.rent-deposit-check` → `launchd/rent_deposit_check_runner.sh`。取り込み→月次チェック→フォロー下書き。送信なし・下書きまで。Slack は下書きが出た時と失敗時だけ。2026-12-16）
- [x] 人が頼む: `python scripts/jarvis_property_occupancy_monthly.py --push`（下記）
- [ ] 紙明細の写真: 届いたら Miss Lemon が読み取り `.jarvis_state/hp_remittance_<棟>_<年月>.json` に置く（工程3・手動）

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| CLI | ○ | `jarvis_property_occupancy_monthly.py`（明細を読む・Supabase に保存） |
| 外部連携（API） | ○ | Supabase（`property_units`・`property_occupancy_events`・`sync_meta`）。鍵は `.env.jarvis_private` の `JARVIS_SUPABASE_*` |
| launchd | ○ | 既存 dashboard-push に同居（新しい定時は作らない） |
| チャット・AI | △ | 工程3の写真読み取りだけ（定額枠の Miss Lemon）。実行時に従量 API は呼ばない |
| 送信・対外 | × | |

**人が確かめる**: 工程8（確認ボタン: 入居／空室／保留）。秘密は MD に書かない。公開リポに物件名・金額・取引先名を書かない。

## 4. 報告先（Slack）

| 種別 | 行き先 |
|---|---|
| 号室の変化・新しい確認待ち・読めない明細・反映ずれ | `#report`（`--agent 118`。変化なしの日は送らない） |
| スクリプトが落ちた | dashboard-push のログ（`~/Library/Logs/jarvis_dashboard/`） |

## 5. 成果物の置き場

- 依頼・完了条件: [`TASK.md`](./TASK.md)／入力 `input/`／成果 `output/`／検証 `tests/`／設定 `config/`／履歴 `logs/`

## 6. 判断の記録

- 保存先: `sync_meta.occupancy_decisions`（decision_id・号室|月・明細からの案・本人の選択・本人の理由・scope=this_time・run_id）。確認待ちは `sync_meta.occupancy_confirm_pending`
- 同じ号室|月は一度決めたら再び聞かない（保留も含む）。次の月に食い違えば再び出る

- 事項・AI の案・本人の選択・本人の述べた理由・対象・今回だけ／次回から・期限／取消／改定・実行の番号。
- 実行前に採用済みの基準を読む。読めなければ「読取失敗」と書き、「基準なし」と混同しない。

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-12-06 | ひな形を作成（agent_scaffold.py） |
| 2026-12-06 | 実装: 月次確定スクリプト・確認ボタン・メール判定のぶれ3点・明細の cp 読み（Errno 11）。C棟の1室を手で空室に直した（了承済み） |

## 8. 手で動かす

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
python scripts/jarvis_property_occupancy_monthly.py            # 判定だけ（保存しない）
python scripts/jarvis_property_occupancy_monthly.py --push     # 保存＋変化時だけ #report
python scripts/jarvis_property_occupancy_monthly.py --push --no-slack
```

結果: `.jarvis_state/occupancy_monthly.json`（run_id・plan・反映確認）

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private` か GHA Secret。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。

- 変数 `JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY` … 相手の Supabase
- 棟・号室の一覧 … Supabase の `property_units`。相手の物件で作り直す
- 送金明細の読み方 … `scripts/jarvis_property_occupancy_monthly.py` と `scripts/jarvis_rent_deposit_ingest.py`。管理会社ごとに明細の形が違うので、相手の明細で確かめる
- 空室にする決まり（§1 の4つ）… 相手の基準で決め直す
- launchd のラベル名 … install スクリプトと plist に作った人の名前が入る。相手の名前に直す
- 未確認: 相手の管理会社の明細で、どこまで自動で読めるか

## 入れる物の一覧

- Mac の Python 環境（runner の既定は `~/selenium_env/venv/bin/python`）と `supabase`
- Supabase（`JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`）の表 `property_units`・`property_occupancy_events`・`sync_meta`
- 明細の PDF を集める仕組み（111 の取込。入れ方は 111 の同じ節）
- launchd: `launchd/install_dashboard_push_launchd.sh`（毎日 12:30 の中で動く）・`launchd/install_rent_deposit_check_launchd.sh`（毎月3日・15日）
- Slack の `#report`（投稿の入れ物は `scripts/jarvis_slack_webhook_post.py`）
