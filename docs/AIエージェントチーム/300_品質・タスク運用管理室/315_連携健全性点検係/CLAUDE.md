# 連携健全性点検係

> **作業を始めたら、まず [`PROGRESS.md`](./PROGRESS.md) を読む。**  
> 本線: 日曜21:00 GHA検知 → `#ops`。Mac補完: 日曜21:45 `--remediate-once`（1回トライ→結果）。  
> **運用引き上げ**: 日曜 cron（schedule）成功を大佐（不在時は番頭さん。78_）がセッションついでに確認→sync（`docs/promote-to-ops.md`）。手動dispatchだけでは上げない。

ID: **315**（ビルダー「週次取込点検係」を拡張した体）。  
WeStudy／GitHub Actions の失敗、LINE オープンチャット取込、**Gmail OAuth token（スコープ・refresh）** の健全性を見て、異常なら既知手順を1回試し、`#ops` / `#consult` に出す。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/315](https://jarvis-dashboard-amber.vercel.app/agent-team/315)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_S5g_i7CCiE0P6RKIp2_MkMTA](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_S5g_i7CCiE0P6RKIp2_MkMTA)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_S5g_i7CCiE0P6RKIp2_MkMTA](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_S5g_i7CCiE0P6RKIp2_MkMTA)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図: [`flow.md`](./flow.md)
- FlowForge「エージェントへの指示」貼付: 全文は非公開リポ project-GE-private の `flowforge_エージェントへの指示.private.md`（いけともさんの受講者向け資料のため・2026-12-06。公開側の [`flowforge_エージェントへの指示.md`](./flowforge_エージェントへの指示.md) は置き場の案内だけ）（たたき台。下の表が実装正）
- 異常時: [`docs/incident-flow.md`](./docs/incident-flow.md)

### FlowForge指示 → 実装の具体化（2026-10-11）

| FF上のステップ | 実装の正 |
|---|---|
| 開始トリガー 日曜21:00 | GHA `ops-health-315.yml`（cron UTC 日曜12:00） |
| GHA実行結果取得 | 315自身のmain完了履歴＋既存 `jarvis_westudy_weekly_check.py` |
| Square（オプチャ常駐）/ CHRLINE health | **GHAではスキップ**。Mac日曜21:45に、常駐 `com.matsunoma.line.openchat.watch` の状態ファイル（`.chrline_open_chat_watch_status.json`）でSquareを自動判定（liveなし）。CHRLINE healthはCHRLINE health（baseline保存なし。`line_unofficial_poc/.venv` のpythonを子プロセスで呼び読取のみ。失敗時は理由=モジュール不足/タイムアウト/venvなし等を説明に出す）を参照 |
| Gmail token ヘルス | **GHAではスキップ**。Mac: `jarvis_gmail_token_health`（send欠落・refresh欠如を検知） |
| 健全性レポート | `jarvis_ops_health_315.py` が本文生成 → `#ops` |
| 1回トライ | Mac: オプチャ health push → recover_worker／watch resume。**Gmail・WeStudyは自動復旧しない** |
| 要判断通知 | `#consult`（1回トライ後も未解決／Gmail再同意要。流れ: `docs/incident-flow.md`） |
| 終了報告 | **常に `#ops`**（成功も異常も。チャット／`#report` なし） |

## 1. 役割

- やること:
  - WeStudy 週次: `jarvis_westudy_weekly_check.py` 等で成功／Fail を確認
  - LINE オプチャ（**Mac 21:45**）: 健全性数値化＋異常時は既知復旧を**1回**
  - **Gmail token（Mac）**: スコープ不足・refresh 欠如を検知し `#ops` に載せる（estate send 欠落時は `reauth_estate_gmail_send.py` を案内）
  - 成功なら `#ops` に修正済、ダメなら `#ops` 未解決＋`#consult`
- やらないこと:
  - 815 の返信提案
  - 構造限界（Square 401・削除済みスレ）を無理に「直した」ことにする
  - YAML 大量追記・QR／**Gmail ブラウザ再同意**を無確認で進める
  - WeStudy 週次の自動再実行
  - `#report` やチャットへの定時報告

## 2. 動き出す合図

- [ ] 人が頼む（手動・`workflow_dispatch`）
- [x] **時間（本線）: 毎週日曜 21:00 JST — GitHub Actions `ops-health-315.yml`**
- [x] **時間（Mac補完）: 毎週日曜 21:45 JST — launchd `--remediate-once`**
- [x] 何かが届いたら（WeStudy 週次 GHA Fail 通知等 → 手動または次回定時）
- [x] **時間（鮮度監視）: 毎日 08:20・18:20 — launchd `jarvis_freshness_watch.py --post`**（`config/freshness_slo.yaml` の成果物が上限より古くなった／回復したときだけ `#ops`。AI なし）
  - Drive の `CLAUDE.md` は短い案内なので、全文一致ではなく「読めて Git 正本の場所を指しているか」を見る（2026-12-09・`drive_team_rules`）
  - 新着なしの猶予は `config/freshness_slo.yaml` の任意設定 `quiet_grace` に集約。同じJSONの生存時刻が指定時間内なら成果物の上限を延長し、生存時刻が欠落・不正・未来・古い場合は元の上限を維持する。採用した上限は表示・通知・保存の `effective_max_age_h` で確認する（2026-12-21）。

旧: launchd 日曜 09:15 は廃止（21:45 に置換）。

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | ログ・MD 件数 |
| 外部連携 | ○ | `gh`（週次結果）・Slack Webhook |
| CLI | ○ | `jarvis_ops_health_315.py`（GHAは `--cloud`／Macは `--remediate-once`） |
| ブラウザ | △ | 必要時のみ |
| 画面操作 | △ | QR は人がスキャン |

**人が確かめる**: QR 再ログイン、**Gmail ブラウザ再同意**（`reauth_estate_gmail_send.py` 等）、YAML 大量追記、構造限界の受容判断、WeStudy 再実行。

## 4. 報告先（具体）

| 種別 | 行き先 | 手段 |
|---|---|---|
| 定期・結果（本線・Mac） | Slack **`#ops`** | `jarvis_slack_webhook_post.py --channel ops` |
| 要判断（1回トライ後未解決） | Slack **`#consult`** | 同スクリプト `--channel consult` |
| 出さない | `#report`・FlowForge「チャットに報告」 | 業務報告と混ぜない |

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | Jarvisに依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

受け渡しの正本は [`78_受け渡し体制`](../../78_受け渡し体制_20261222.md)（2026-12-22）。窓口は大佐（不在時は番頭さん）。依頼・進捗は #ai-hub の同じ案件スレッドで案件ID・担当・次の手をそろえる。状態は既存Supabase表、添付・長文はDrive。上の「Jarvisに依頼」は「大佐（不在時は番頭さん）へ」と読む（形式自体は変えない）。

## 5. 成果物の置き場

- スクリプト: `scripts/jarvis_ops_health_315.py` / `jarvis_westudy_weekly_check.py` / `jarvis_gmail_token_health.py` / `jarvis_openchat_recover_worker.py`
- launchd: `launchd/install_ops_health_315_launchd.sh`（Sun 21:45）
- ルール: `jarvis-openchat-thread-health.mdc` / `jarvis-westudy-weekly-watch.mdc`
- WeStudy Drive 添付アーカイブ（Mac・日曜 08:00）の認証（2026-11-29〜）: 1Password「エージェント」保管庫の `westudy.co.jp` → 無ければ従来の `.env`。失敗したら `launchd/westudy_gdrive_archive_runner.sh --check-auth` と `~/Library/Logs/jarvis_westudy_gdrive/` で、どこが読めないかを見る
- WeStudy の Drive アーカイブと HTML バックアップ（日曜 12:00・`launchd/westudy_html_backup_runner.sh`、認証は同じ読み方）の「Resource deadlock avoided」: 同期フォルダのオンライン専用ファイルを launchd から開くと出る（手で動かすと出ない）。runner が `scripts/macos_materialize_dataless.py` を通すことで防ぐ（2026-11-29）。launchd から同期フォルダを読む仕組みを足すときも通す。取り切れていない回は成功にしない
- Gmail: `docs/GCP_OAuth本番移行_Jarvis_20260826.md` / `reauth_estate_gmail_send.py`
- コマンド正本: `docs/運用コマンド一覧.md`
- ログ: このフォルダ `logs/` ／ `~/Library/Logs/jarvis_ops_health_315/`

## 6. 作業手順（チェックリスト）

1. GHA 日曜21:00: `--cloud --post` → `#ops`
2. Mac 日曜21:45: `--remediate-once --post` → 異常なら1回トライ→再点検→`#ops`
3. 未解決なら `#consult`
4. QR や大量YAMLが必要なら人が対応

### 一括

```bash
# GHA本線と同じ（cloud）
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
~/selenium_env/venv/bin/python scripts/jarvis_ops_health_315.py --cloud --post --mark-checked

# Mac補完（1回トライ）
~/selenium_env/venv/bin/python scripts/jarvis_ops_health_315.py --remediate-once --post --mark-checked

# 安全確認（投稿・復旧ともしない）
~/selenium_env/venv/bin/python scripts/jarvis_ops_health_315.py --remediate-once --dry-run
```

停止: `JARVIS_OPS_HEALTH_315_DISABLE=1`

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-10-09 | ハブ初期化・候補として作成（案A: 週次取込＋オプチャ統合） |
| 2026-10-09 | 3桁化（旧20_ → 315）。ビルダー部門「品質・タスク運用管理室」配下へ |
| 2026-10-11 | 下準備プラン1体目として具体化。`jarvis_ops_health_315.py` → Slack `#ops` 報告1通 |
| 2026-10-11 | Phase H: launchd 日曜 09:15（のち本線外し） |
| 2026-10-11 | **本線＝GHA 日曜21:00**。報告＝`#ops` のみ具体化。`--cloud`。状態＝運用確認 |
| 2026-10-11 | FlowForgeきっかけ／報告確定＋「エージェントへの指示」生成・具体化表を追記 |
| 2026-10-11 | 伴走再開: `PROGRESS.md`・GHA手動検証／Mac補完方針の docs。状態は運用確認のまま |
| 2026-10-11 | **検知→1回トライ→結果**: `--remediate-once`＋launchd 日曜21:45。パートナー確認依存をやめる |
| 2026-10-15 | **Gmail token モニター**を役割に追加（Mac 点検・`#ops`／欠落時 `#consult`。自動再同意なし） |
| 2026-10-24 | **鮮度監視（デッドマンスイッチ）**を追加。エラー検知では拾えない「止まって何も出ない」失敗（オプチャ【スレッド】が 9/30〜10/24 の 3 週間 0 件）を、成果物の最終成功時刻で検知。通知は状態が変わったときだけ・担当と最初の一手つき |

## 315-A 確定工程への整合（2026-11-22）

- 実装計画・工程別照合・安全境界・検証は [`docs/315a-alignment.md`](docs/315a-alignment.md)。315-Bの日次監視とは独立。
- 安定が7日を超えても毎週 #ops に `:large_green_circle: 315 連携 異常0件` を含めて報告する（異常時の本文・名義・宛先は維持）。正常時も週次 #ops 報告を通す（確定FlowForgeの終了工程に合わせ quiet-green 抑止を外す）。専用Webhook欠落時は未投稿エラーとし、#reportへ転送しない。
- 「点検実行」の成功／部分成功／失敗と、健全性OK／要フォロー／未解決は別に表示する。cloudのMac委譲は部分成功。
- Squareは常駐の状態ファイルで判定: state=running・最終確認(heartbeat_at)が24時間以内・書込エラーなしでOK。stopped/書込エラーは異常、ファイルなし・古い(24h超)・不正は確認不能（理由つき）として#ops／#consult。上限24hの理由: 常駐はheartbeatを約1分ごとに更新するため、週次174hでは停止を1週間見逃す。スリープ・再起動の余裕として24h。最終追記時刻は参考表示のみ（新着なしは正常）。手動の保存済みprobe（`.jarvis_state/square_probe.json`）は判定に使わず表示もしない（手動・7/5以降未更新で、常駐の判定と食い違うため）。途中承認・AI分析・新規復旧は足さない。

## 315-B 300番台 停止・空回り監視（日次・2026-11-22）

- FlowForge 315-B（`flow_ZQIfYZY4GJF2XspXY8i0sGWD`）の実装。毎日 08:20・18:20、既存の鮮度監視の launchd に相乗り（AI なし）
- 対象 311・312・313・314・317（312 は collect の実行だけを 80h で見る。reflect の成功は数えない＝workflow の run-name と config の `title_contains`）。停止＋空回り（311・313）→ 異常の発生・回復だけ `#ops`、結果は `.jarvis_state/stall_watch_315b.json` と `/agent-team`「週次稼働」タブ
- 実装の正・工程の対応・最終成功の取り方: [`315-B_停止空回り監視_20261122.md`](./315-B_停止空回り監視_20261122.md)

## 定時の見張り（全室・30分ごと・2026-12-11 アイテム419）

- 全室の定時（Orca 定時・GitHub の schedule・Mac の launchd）を外から集め、5つの状態（🟢異常なし／🟡空振りの疑い／🔴異常・失敗／⚫止まり／⚪見張りなし）を決める。AI なし・Slack に出さない
- 実装: `scripts/jarvis_schedule_watch.py`（収集と判定）・`scripts/jarvis_heartbeat.py`（各室の書き込み口）・設定は `config/schedule_watch.yaml` の1か所
- 入口: launchd `com.matsunoma.jarvis.schedule-watch`（30分ごと。`scripts/install_schedule_watch_launchd.sh`。2026-12-11 松野さん了承）。315 鮮度監視から呼んでも同じ結果になる
- 保存: Supabase `schedule_heartbeats`（1行＝定時×日）と `sync_meta.schedule_watch_meta`。Mac は `.jarvis_state/schedule_watch/state.json`
- ⚫🔴は `.jarvis_state/schedule_watch.json` に出し、既存の「315監視の異常→ラス隊長が1手で直す」の事前チェックが読む。夜の総まとめ用の1行は `jarvis_schedule_watch.py night-line`
- 鮮度監視（成果物が新しいか）とは役目を分ける。こちらは「実行があったか」
- 設計と棚卸し: [`72_定時の見張り_棚卸しと設計案_20261211.md`](../../72_定時の見張り_棚卸しと設計案_20261211.md)／各室の書き方: [`73_定時の見張り_各室の書き方_20261211.md`](../../73_定時の見張り_各室の書き方_20261211.md)

## CHRLINE retry キュー exhausted の扱い（2026-11-22）

- 警告は「前回から新しく増えた exhausted」で判定（baselineなしは残り件数）。固定の過去分は `line_unofficial_poc/chrline_retry_queue_archive.py` で退避（既定dry-run／`--apply`は人了承後。削除せず別ファイルへ、バックアップ付き。出力は件数のみ）。
- 点検の「直近decode標本なし」は新着が無い週にも起きる。decode_stats は seen>0 の実行だけ追記する仕様→ 実装済み: 標本0でも sync 最終成功（キュー/health更新時刻）が48時間以内なら「新着なし＝OK」（理由を説明に表示）。syncも古い/不明なら従来どおり確認不能。

## 人に渡す時に変える所

書き方の手本: [`docs/人に渡せる作り_書き方の手本_20261212.md`](../../../人に渡せる作り_書き方の手本_20261212.md)。値はここに書かない（本物は `.env.jarvis_private`。変数の名前は [`config/personal.example.env`](../../../../config/personal.example.env)）。

- 点検する対象の一覧 … `scripts/jarvis_ops_health_315_sources.py`（Gmail トークン・WeStudy・LINE オープンチャットなど）。相手が使う連携だけに差し替える
- 鮮度監視 `scripts/jarvis_freshness_watch.py` … `config/freshness_slo.yaml` の `FRESHNESS_ADMIN_ACCOUNT_EMAIL`（差し替え）を接続確認と Drive 同期パスに使う。環境変数または `.env.jarvis_private` に設定する。未設定なら変数名を表示して停止する
- 変数 `JARVIS_PYTHON_MAC` … 点検で使う Python（任意。無ければホーム直下 `selenium_env/venv/bin/python`、それも無ければ今の Python）
- 変数 `JARVIS_GMAIL_TOKEN_HEALTH_DISABLE` … `1` で Gmail トークンの点検を止める
- 報告先 … 相手の Slack `#ops` の Webhook（値は Secret）
- GHA … `.github/workflows/ops-health-315.yml` の Secret を相手の物に
- 未確認: LINE・WeStudy を使わない相手の既定の一覧

## 入れる物の一覧

- Python 3.11（GHA）／Mac は上の Python
- GitHub Actions（`ops-health-315.yml`）と launchd（Mac）
- Gmail の OAuth トークン（Mac 側の置き場は 111 の同じ節）
- Slack の Webhook（`#ops`）
- 動作確認: `python3 scripts/jarvis_ops_health_315.py --help`

### 続く赤の判定ずれ（2026-12-19）

- 週次GHA点検の前回完了は8日（192時間）以内を正常とする。点検自身の実行中は前回完了を見るため、週次間隔に1日の遅延余裕を持つ。失敗・取消の結果は期間内でも異常、未来・日時不明・期限超過は確認不能のまま。
- 鮮度監視と週次点検は別の信号として確認する。正常な312起票候補の判断待ちは黄。過去のSlack投稿・KPI履歴を今回の修正で書き換えない。

### オプチャ朝夕バッチの赤は本物だった（2026-12-26）

- 12/25 の朝・夜の2回は、時刻どおり起動したが `mac_line_running` で見送り（終了コード75）。前日 24:00 すぎに調べ物で裏から開いた LINE.app が残っていた。上限14hは、07:40・20:30 の間隔（最長12時間50分）に合っているので変えない。
- `config/freshness_slo.yaml` の最初の一手を、見送りの理由が残る `launchd.out.log` に直した。Mac版LINE を開かない決まりは `AGENTS.md`。
