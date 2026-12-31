# Jarvisダッシュボード更新係

複数ツールから同じフォルダを開いて使う指示書。直した運用知見はこのファイルに追記する。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/814](https://jarvis-dashboard-amber.vercel.app/agent-team/814)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_wkFbA0v6bq3ouq9dmpX-cxc1](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_wkFbA0v6bq3ouq9dmpX-cxc1)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_wkFbA0v6bq3ouq9dmpX-cxc1](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_wkFbA0v6bq3ouq9dmpX-cxc1)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図（あれば）: [`flow.md`](./flow.md)

## 1. 役割

- やること: Jarvisダッシュボード（triage/watch/cards/メトリクス等）の定期投影・更新サイクルを回す。松野が見たい画面が鮮度落ちしないようにする。実装状況ページ（/agent-team）の鮮度も見る（読むだけ・Q4=A）。
- やらないこと: 対外送信・秘密のチャット掲出・UIの独断大幅改修（改修案は#consult）。

## 2. 動き出す合図（4種のいずれか）

- [ ] 人が頼む
- [x] 時間（スケジュール）: 時間（例: 朝・パートナー確認後・夜間）。失敗見回り。
- [ ] 何かが届いたら（イベント）:
- [x] 変化・失敗を見回ったら: 投影失敗・鮮度切れ

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | |
| 外部連携（API/MCP） | ○ | Supabase投影・所定API |
| CLI | ○ | 定めた runner / push |
| ブラウザ | △ | 確認用 |
| 画面操作 | × | 原則しない |

**人が確かめる（必須）**: お金・外に出す・消す。UIの破壊的変更。

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 異常（push 失敗・push ログの新しい穴・画面や /agent-team が古い・読めない） | Slack `#ops`（5行まで） |
| 問題なし | **投稿しない**（`logs/` のみ） |
| 要判断・相談 | Slack `#consult` |
| Webhook（秘密） | env キー名のみ |

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | 大佐に依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

## 5. 成果物の置き場

- このフォルダ内: `logs/`
- 外部正本: Jarvisダッシュボード / KURASHIFT（Vercel）・Supabase投影

### 神大家運営の作業履歴（2026-11-01）

事前に松野さんと案件・作業項目を決め、項目別で実行結果と根拠を残す。エージェントで確認できない内容は本人への質問と回答を紐づける。時間不明を0扱いせず、本人確認済み・推計・エージェント処理を区別する。

手順: `docs/神大家運営_作業項目と実行履歴_20261101.md`。記録: `scripts/jarvis_kamiooya_work_history.py`、投影: Jarvis用Supabase `sync_meta.kamiooya_work_history`、閲覧: `/kamiooya/history`。セッション終了時に記録・同期する。

画面からの作業追記・時間訂正・質問回答も可能。訂正は旧記録を残して追記し、訂正後だけ集計する。CLIの `--push` は画面入力を読み戻してIDでマージする双方向同期。古いJSONの直接upsertで画面入力を消さない。競合する時間訂正は本人に確認する。

## 6. 作業手順（チェックリスト）

1. 対象ページ／投影ジョブを確認
2. runner / push 系を実行（dry-run可）
3. **要フォロー時だけ** Slack #ops へ短文。OKは logs のみ
4. 失敗は logs/ に残す

### 一括（Phase L）

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
~/selenium_env/venv/bin/python scripts/jarvis_ui_cycle_814.py --dry-run   # 読むだけ
~/selenium_env/venv/bin/python scripts/jarvis_ui_cycle_814.py --post      # 問題の時だけ #ops
# 投影も回す: zsh launchd/dashboard_push_runner.sh
# 確かめるだけ: zsh launchd/dashboard_push_runner.sh --check（設定の有無）／--dry-run（動かす工程の表示。どちらも何も動かさない）
```

本線時間: launchd `dashboard-push` **12:30**（ui_cycle は異常の時だけ `#ops`）。  
814 の点検は `jarvis_ui_cycle_814.py`（push の終了コード・push ログの穴・画面5件の鮮度・`/agent-team` の鮮度。§6b）。815 との共有はやめた（Q6=A・2026-12-26 松野さん）。  
push が落ちた日も ui_cycle は走り、`--push-rc` で受けた終了コードを `#ops` に出す（Q3=A・2026-12-26 松野さん。`scripts/tests/test_dashboard_push_runner_814.py`）。外側の番人は Mac が止まった日を受け持つ。  
push などが固まった日は、runner の時間上限（push は40分）で止めて点検まで進む（exit=124・2026-12-27）。Mac の電源が落ちた日はその回は点検できず、次の 12:30 がログの穴（`no_end`）として知らせる。  
画面が古いまま続く日は、12:30 の 814 と翌朝 07:00 の外側の番人の両方が `#ops` に出る（1日2通）。  
停止: `JARVIS_UI_CYCLE_DISABLE=1`  
runner の使い方・設定（Python・ログ置き場・Vpass の画面なし／開かない）は `launchd/dashboard_push_runner.sh` の先頭のコメント、見本は `config/dashboard_push_runner.example.env`（アイテム570・2027-01-01。既定の動きは変えていない）

## 6b. 毎日の点検（運用・2026-12-27 松野さん）

12:30 の push の後に runner が `jarvis_ui_cycle_814.py --post --push-rc <rc> --current-log <今回のログ>` を呼ぶ。部品は `jarvis_dashboard_trial_814.py`。新しい定時は無い。

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
~/selenium_env/venv/bin/python scripts/jarvis_ui_cycle_814.py --dry-run     # 読むだけ（何も書かない・送らない）
~/selenium_env/venv/bin/python scripts/jarvis_dashboard_trial_814.py trial  # 手の確認（#ops に送らない・known_holes.json は書かない）
python3 -m unittest scripts/tests/test_dashboard_trial_814.py scripts/tests/test_dashboard_ui_cycle_814.py
```

- 見るもの: ①今回の push の終了コード ②push ログ（0 バイト・終了行なし・抜けた日・終了コード非0）③画面別の鮮度（sync_meta の `*_pushed_at`）④`/agent-team` の同期の時刻（8日。Mac の写しが古い時は origin/main も読む）。
- `#ops` に出すのは **failed（push 失敗・新しい穴・古い）と、読めない時だけ**。投稿側が足す「判定:」の行を入れて5行まで。正常・既知の穴だけの日は出さない。点検そのものが落ちた時・記録を書けない時も1行出す（種類名だけ）。
- 記録は `~/git-repos/.jarvis_state/814/`（trial.log・runs/・latest.json・known_holes.json）。`#ops` が届かなかった回は穴を「既知」にしない（次の回にもう一度知らせる）。
- **既知の穴の扱い（Q8・決定＝B・2026-12-27 松野さん）**: push ログの穴（0 バイト・終了行なし・終了コード非0・抜けた日）は、初めて見つけた回は failed、2回目以降は初回検出日つきの「既知」として partial。新しい穴だけ failed。既知は一覧（報告の行）に出し続け、直近3日の窓を外れたら消える。記録は `~/git-repos/.jarvis_state/814/known_holes.json`（壊れて読めない時は全部を新しい穴として扱う）。画面の古さ・`/agent-team` には使わない。12/20 の 0 バイトは push 失敗の証拠ではない（10/26・12/20 に多数の push ログがまとめて空になった。原因は未確認）。
- 本番の点検は Supabase へ書かない（select だけ）・消さない。
- **画面の鮮度の目安（Q2・決定＝A・2026-12-25 松野さん）**: triage・watch・cards は 30h、お金系の finance・subscriptions は 48h を超えたら「古い」。定義は `scripts/jarvis_dashboard_trial_814.py` の `MONEY_SCREEN_IDS`・`FRESH_MAX_H`・`MONEY_FRESH_MAX_H` の1か所（試運転と外側の番人が使う）。
- **`/agent-team` の鮮度（Q4・決定＝A・2026-12-26 松野さん）**: 同期の確認時刻（`agentTeamSyncState.json` の `checked_at`）が 8日を超えたら「古い」。定義は `AGENT_TEAM_MAX_H` の1か所。同期そのもの（GHA `agent-team-sync` の土曜の週1）は変えない。
- 抜けた日の数え方などほかの閾値は**仮置き**。決めるのは松野さん（`flow.json` の `decisions`）。

## 6c. 現状（2026-12-27 運用）

| 区分 | 内容 |
|---|---|
| 稼働 | launchd `dashboard-push` 12:30 → push → `jarvis_ui_cycle_814.py`／停止スイッチ |
| 外側の番人（Q1=B） | GHA `jarvis-dashboard-outer-watch-814.yml` が毎朝 07:00 JST に画面別の鮮度と main の `agentTeamSyncState.json` を読むだけ（Q4=A）。古い・読めない時だけ `#ops` |
| 出さない（Q5=A） | 週1の生存確認の1行は出さない |
| 未確認 | push の後に組み込んだ点検の本番の初回／画面に出たか（保存の時刻まで）／12/20 の 0 バイトのログの原因 |

別件（Obsidian 読取 API・履歴画面の訂正）は 814 の役目ではない（Q7=A・2026-12-27: `TASK.md` 末尾の「別件の記録」のまま残す。動きは変えない）。

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-10-09 | スタブ作成（俯瞰UI更新担当） |
| 2026-10-11 | Phase L: `jarvis_ui_cycle_814_815.py`＋dashboard-push 後 `#ops` |
| 2026-10-16 | `#ops` は要フォロー時のみ（OKは投稿スキップ） |
| 2026-12-22 | Q1=B（松野さん）を反映。外側の番人 GHA を追加（読むだけ・古い時だけ #ops）。Q2〜Q8 は未決のまま |
| 2026-12-22 | 試運転2回目で finance『時刻が読めない』。原因は書き手ではなく試運転の時刻パース（Python 3.9 が小数5桁の updated_at を読めない）。parse_ts を直しテスト追加。0 バイト穴の扱いは Q8 に追加 |
| 2026-12-22 | flow.json を実物で埋め直し（n01〜n13・未決 Q1〜Q8）。試運転 `jarvis_dashboard_trial_814.py`＋テスト22件。実読で 12/20 の push ログ 0 バイトを検出（既存点検は見逃し） |
| 2026-12-25 | Q2=A（松野さん）を反映。画面の鮮度の目安を 30h・お金系 48h に決定し、お金系の区分をコードの1か所にまとめた |
| 2026-12-26 | Q5=A（松野さん）を反映。週1の生存確認は出さない（動きは変えない） |
| 2026-12-26 | Q4=A（松野さん）を反映。毎朝の外側の番人が `/agent-team` の鮮度（8日）も読む（同期の週1は変えない） |
| 2026-12-26 | Q3=A（松野さん）を反映。push が落ちた日も点検と `#ops` まで届くように runner と ui_cycle を直した（定時の登録は変えない） |
| 2026-12-26 | Q6=A（松野さん）を反映。814 の点検を `jarvis_ui_cycle_814.py` に分け、push の終了コードと画面5件の鮮度を見る（815 の判定は同じ。定時の登録は変えない） |
| 2026-12-27 | Q7=A・Q8=B（松野さん）を反映。別件はそのまま。push ログの既知の穴は初回検出日つきで partial。問いは全部決定 |
| 2026-12-27 | 運用へ（松野さん「上げる（表示を運用に・異常の時だけ #ops）」）。push ログの穴・`/agent-team` の点検を 12:30 の点検に組み込んだ |
| 2026-12-27 | 本番初回の 12:30 は点検まで届かず（電池切れで 12:50 にスリープ→復帰失敗で再起動）。あわせて push が固まっていたため、runner の各工程に時間上限を付けた |
| 2027-01-01 | アイテム570: runner に使い方・`--check`・`--dry-run`・設定（Python・ログ置き場・timeout・Orca・Vpass を開かない）を足した。既定の動きと定時の登録は変えない |

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private` か GHA Secret。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。

- ダッシュボードの URL と Supabase … 変数 `JARVIS_DASHBOARD_URL`・`JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`
- 見る画面と、古いとみなす時間 … `scripts/jarvis_dashboard_trial_814.py` の設定（`FRESH_MAX_H`・`MONEY_FRESH_MAX_H`・`MONEY_SCREEN_IDS`・`AGENT_TEAM_MAX_H`）
- 神大家運営の作業履歴の段 … 作った人の仕事の記録。相手には要らないので外す
- 止める … 変数 `JARVIS_UI_CYCLE_DISABLE`・`JARVIS_DASHBOARD_OUTER_WATCH_814_DISABLE`
- launchd のラベル名 … install スクリプトと plist に作った人の名前が入る。相手の名前に直す

## 入れる物の一覧

- Mac の Python 環境（runner の既定は `~/selenium_env/venv/bin/python`）と `supabase`・`requests`
- `apps/jarvis-dashboard` 一式（入れ方はその `README.md` の同じ節）
- launchd: `launchd/install_dashboard_push_launchd.sh`（毎日 12:30）
- GHA の定時: `.github/workflows/jarvis-dashboard-outer-watch-814.yml`（毎朝 07:00・読むだけ）
- Slack の Webhook `SLACK_WEBHOOK_AI_TEAM_OPS`
