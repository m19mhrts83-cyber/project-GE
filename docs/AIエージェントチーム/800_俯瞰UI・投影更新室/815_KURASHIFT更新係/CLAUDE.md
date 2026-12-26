# KURASHIFT更新係

複数ツールから同じフォルダを開いて使う指示書。直した運用知見はこのファイルに追記する。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/815](https://jarvis-dashboard-amber.vercel.app/agent-team/815)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_Xy85GrVwta9qwVlLQcHAwNjI](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_Xy85GrVwta9qwVlLQcHAwNjI)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_Xy85GrVwta9qwVlLQcHAwNjI](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_Xy85GrVwta9qwVlLQcHAwNjI)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図（あれば）: [`flow.md`](./flow.md)

## 1. 役割

- やること: KURASHIFT（deals・買い進め・物件投影等）の定期更新サイクルを回す。松野が俯瞰する画面の鮮度を保つ。
- やらないこと: 問合せ対外送信の独断実行・Tier3無断ON・秘密掲出。

## 2. 動き出す合図（4種のいずれか）

- [ ] 人が頼む
- [x] 時間（スケジュール）: 時間（日次／買い進め関連の後）。deals停滞・取込失敗の見回り。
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
| 問題あり（投影失敗・鮮度48h超等） | Slack `#ops`（1〜2行） |
| 問題なし | **投稿しない**（`logs/` のみ） |
| 要判断・相談 | Slack `#consult` |
| Webhook（秘密） | env キー名のみ |

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | Jarvisに依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

## 5. 成果物の置き場

- このフォルダ内: `logs/`
- 外部正本: Jarvisダッシュボード / KURASHIFT（Vercel）・Supabase投影

## 6. 作業手順（チェックリスト）

1. deals/候補/取込の鮮度を確認
2. 更新スクリプトまたは定められたジョブを実行
3. **要フォロー時だけ** Slack #ops へ短文。OKは logs のみ
4. 要判断は #consult

### LINEオプチャの正本と監視

- 正本MDはOneDrive `P815_神大家オプチャ/*/5.やり取り.md`。ここからSupabase `line_openchat_logs`へ差分取込する
- **AI ナビまでの経路（2026-12-08 確認）**: md →（毎日の回 `jarvis_kurashift_openchat_sync.py --apply`、新規・変更だけ staging）→ kamiooya-qa（東京・接続先は `scripts/kamiooya_target.py`）`line_openchat_logs` →（`jarvis_openchat_publish.py --apply`）ready / excluded →（GHA `westudy-raimo-weekly.yml` の `embed_to_supabase.py`、毎日 8:00 JST 目安・ready だけ）embedding。AI ナビ（Edge Function `semantic-search`）はキーワード検索・一覧・スレッド表示が `ingest_status='ready'`、意味検索（`match_openchat_semantic`）が ready かつ embedding ありを読む。添付は `source_system='line_openchat_attachment'` で md には無い
- **突き合わせ（2026-12-08）**: 毎日の回の publish の後に `scripts/jarvis_openchat_reconcile.py --write-health` が md の全 id → DB → 公開状態 → 埋め込みを読むだけで突き合わせ、件数だけを `~/.local/share/jarvis/openchat-ops/openchat_reconcile_health.json` に残す。同じ id になる重複ブロックは抜けと分けて数える。夜の点検 N9 が「DB に無い」「staging のまま」「公開後48時間埋め込みなし」「36時間未実行」で赤。閾値は同スクリプトの【差し替え】
- 取込の照合は投稿時刻を「同じ瞬間か」で比べる（DB は UTC で返るため、2026-12-08 まで直近14日の約1,300行を毎回「変更あり」で staging に戻して書き直していた）
- Google Drive `【with Grok bot】` は任意の二次出力。日次本線からは外し、必要時だけ `--export-grok` で明示実行する
- スレッドは30日経過でアクセス不能になるため、削除済み404は想定内。stateでdeleted化し日常取得をスキップする
- 健全性attentionは、返信または新着スレッド通知など「スレッド活動の証拠」があるのに取得できない場合に限る。メイン投稿だけでは取りこぼし扱いにしない
- **週1巡回（2026-12-08 松野さん決定・有効化は松野さんの確認後）**: 毎日の回（7:40/20:30）は「新着ありスレッド」通知が出たスレッドしか追い取りしない。通知に出ない古いスレッドへの返信を30日内に拾うため、`scripts/jarvis_openchat_thread_rotation.py` が登録済みスレッドを週1回（日曜13:10・launchd `com.matsunoma.jarvis.openchat-thread-rotation`）少しずつ順番に回す
  - 道具は毎日の回と同じ `chrline_open_chat_to_md.py --threads-only --thread-mids-from`。同期位置は使い続ける（`--init`／`--reset-continuation` なし、401 でも空にしない `--keep-tokens-on-401`）。スレッドの登録追加はしない。毎日の回の route 別健全性（N6 の鮮度）は書き換えない（`--no-route-health`）。追加の AI API は使わない
  - 毎日の回と同じロック（`openchat-ops/daily.lock`）を取り、取れなければ見送る。常時監視は同じ手順で止めて必ず戻す。再ログイン印があれば LINE に触らず `stopped: relogin_required` を残して止まる（QR ログインはしない）。Mac版LINE 起動中は見送り
  - 直近3日に通知が出たスレッドは毎日の回が取るので除く → 追記件数＝「通知に出ていなかった返信」。結果は `~/.local/share/jarvis/openchat-ops/thread_rotation_health.json`（件数だけ）と `thread_rotation_history.jsonl`、巡回の記録は `thread_rotation_state.json`
  - 1回の本数・間隔・目標日数は同スクリプト先頭の【差し替え】だけで決める。毎日の回がこの30日に取った（＝動きのあった）スレッドに、目標21日で一巡できる分だけ先に枠を取り、残りを静かなスレッドへ回す。`--plan` で一巡日数を LINE に触らず確かめられる
  - 2026-12-08 時点: 対象2,288本（登録2,507本から削除済み・直近通知分を除く）。既定150本/週だと動きのあった243本は21日で一巡、静かな2,045本は210日。**全部を30日内に回すには1回約760本（週1）が要る**ので、本数か頻度は松野さんの判断待ちだった
  - 2026-12-13 松野さん決定: 1回300本/週に増やして様子を見る。同日の `--plan` で対象2,339本、動きのあった170本は21日、静かな2,169本は63日で一巡（30日内に全部は1回約780本が要る＝一巡30日以上の黄は当面続く見込み）
  - 2026-12-20 松野さん決定: 1回800本/週に上げる（現在の既定）。同日の300本の回は約3分で完了。同日の `--plan`（800本）で対象2,402本・動きのあった122本は21日・静かな2,280本は28日で一巡（30日内）。800本でも取得の段の打ち切り（1時間）には十分余裕がある
  - 夜の点検 N8（`scripts/jarvis_night_precheck_openchat.py`）: 前回が失敗・再ログイン停止・監視復帰失敗、前回の成功から15日以上で赤。記録なし・見送り・8日以上・一巡30日以上は黄

### 使い勝手への声（2026-11-10〜）

- KURASHIFT の全画面右下「声を残す」から、松野さんの声が相談メモ（Supabase `kurashift_consultations`、`metadata.kind=app_feedback`、`metadata.path`＝どの画面か、`metadata.tags`、本文）に溜まる
- 画面を直す作業の前と週次の見直しで `status=open` の声を読み、同じ画面・同じ種類の声が2件以上あるものから直す。1件だけの声は聞き返すか、小さく直す
- 直したら `status=decided`、`decision` に何をどう直したか（PR）を書く。直さないと決めたものは理由を書いて `archived`。勝手に消さない
- お金の判断ログの仕組みは `apps/trade-desk/README.md`「お金の判断ログ」。判断箇所を足すときは `DecisionNotePanel` と判断ログ契約 v1 に乗せる

### 一括（Phase L）

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
~/selenium_env/venv/bin/python scripts/jarvis_ui_cycle_814_815.py --agent 815 --post
```

朝: `jarvis_morning_mac_refresh` の kurashift vendor / obsidian pick。  
12:30 dashboard-push 相乗り（`jarvis_ui_cycle_814_815.py --agent 815`）。`#ops` は問題時のみ。停止: `JARVIS_UI_CYCLE_DISABLE=1`

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-10-09 | スタブ作成（俯瞰UI更新担当） |
| 2026-10-11 | Phase L: ui_cycle 報告経路。朝refresh＋12:30相乗り |
| 2026-10-16 | `#ops` は要フォロー時のみ（OKは投稿スキップ） |
| 2026-10-30 | 30日失効404を想定内化。Grok二次出力を日次本線から分離し、スレッド活動証拠ベースの監視へ修正 |
| 2026-11-10 | 使い勝手への声（app_feedback）を拾って直す手順を追加。お金の判断ログ（判断メモ・答え合わせ）導入 |
| 2026-12-08 | LINEオプチャの登録済みスレッドの週1巡回（通知に出ない返信の取りこぼし対策）を追加。有効化は松野さんの確認後。夜の点検に N8 |
| 2026-12-08 | オプチャの md → DB → 公開 → 埋め込みの突き合わせを毎日の回の後に追加（読むだけ・件数だけ）。夜の点検に N9。取込の時刻比較の誤り（毎回約1,300行の書き直し）を修正 |

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private` か GHA Secret。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。

- 見る画面 … KURASHIFT（`apps/trade-desk`）を相手の環境に置いた物
- LINE オープンチャットの正本と経路 … 作った人が入っている会の物。相手の会に直すか、この段ごと外す（会の投稿は会の決まりを先に確かめる）
- AI ナビの接続先 … 変数 `KAMIOOYA_PROJECT_REF`（`scripts/kamiooya_target.py`）
- スレッド巡回の本数・間隔 … `scripts/jarvis_openchat_thread_rotation.py` の先頭の【差し替え】
- 止める … 変数 `JARVIS_UI_CYCLE_DISABLE`
- 点検が子を動かす Python … 変数 `JARVIS_PYTHON_MAC`（`scripts/jarvis_ui_cycle_814_815.py`。無ければ `~/selenium_env/venv/bin/python`）
- まだ変数になっていない所 … 同じ巡回スクリプトに本人の呼び名が残る
- launchd のラベル名 … install スクリプトと plist に作った人の名前が入る。相手の名前に直す

## 入れる物の一覧

- Mac の Python 環境（runner の既定は `~/selenium_env/venv/bin/python`）と `pyyaml`・`python-dotenv`
- `apps/trade-desk` 一式（入れ方はその `README.md` の同じ節）
- LINE の取込（CHRLINE。入れ方は 112 の同じ節）
- launchd: `launchd/install_openchat_md_db_sync_launchd.sh`・`launchd/install_openchat_thread_rotation_launchd.sh`（日曜 13:10）・`launchd/install_dashboard_push_launchd.sh`
