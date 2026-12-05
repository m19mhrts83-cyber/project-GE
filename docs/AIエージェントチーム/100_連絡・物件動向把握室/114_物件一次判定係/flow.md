# フロー — 物件一次判定係（114）

- FlowForge（設計図）: [flow_O1OMOoN2vkVf9SKLD9T_mvBy](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_O1OMOoN2vkVf9SKLD9T_mvBy)
- **実行エンジン（本線）**: Mac Python（Cursor 不要）
  - `scripts/jarvis_property_gate_degraded.py`（heal＋scan＋post）
  - `scripts/jarvis_property_gate_114.py`
- **定期**: launchd `property-gate-114` **毎日 11:15**／朝バンドル（Grok取込直後）／昼 Grok取込 runner 末尾
- 正本: [`23_物件進行ゲート_…`](../../23_物件進行ゲート_Grok調査_20261012.md) · 上限時 [`24_…`](../../24_Jarvis上限時_物件進行ゲート_次善策_20261012.md)

## 送信経路は 114→511 の1本（2026-12-05 松野さん依頼）

| # | 経路 | 種別 | 2026-12-05 以降 |
|---|---|---|---|
| 1 | GHA `kurashift-re-daily-inquiry`（1日4回）Step 4 Tier3 | プログラム | **直接送信をやめた**。候補（即死KW除外・1社1日1通）を 114 の振分（`classify_lane`）へ。A→511 キュー、B→Mac の 114 定期が `#consult`、C→報告のみ |
| 2 | 114 A レーン（試行／Tier3 から） | プログラム | 511 の送信キュー（`enqueue_inquiry_job`, auto）へ |
| 3 | B の Yes（Slack／CLI `jarvis_property_gate_511.py`） | 人→プログラム | 511 の送信キューへ（`--direct` は Mac で即送信） |
| 4 | trade-desk 画面の手動・Tier2 一括 | 人→プログラム | 同じ送信キュー（`re_deal_inquiry_send`）へ積む（既存のまま） |
| 5 | 送信キューの実行: Mac job worker | プログラム | `jarvis_kurashift_re_inquiry.py --send-deal-id`（311 品質ゲートあり） |
| 6 | 送信キューの予備実行: Vercel `/api/inquiry-send-failover`（GHA ping 15分） | プログラム | queued が5分以上残った時だけ |

- **上限（1日3通・月曜起点の週10通 `daily_send_cap`／`weekly_send_cap`）**: 511 側（`enqueue_inquiry_job`）で、JST の当日・当週に積まれた送信ジョブを全経路まとめて数える。自動分（A・Tier3）は上限で止める。人の Yes は止めない（数には入る）。
- **source=orca（117 の代行分）**: 114 で必ず B。511 も自動分としては受け付けない（`orca_requires_b`）。Yes 待ちで止まる。
- **戸建問合せの試行**（12/5〜12/18、両端を含む JST）：通常の114走査が愛知・岐阜・三重の戸建、価格500万円以下、表面13%以上、調整区域外・再建築可・浸水3m未満を確認する。土地値が分かれば A。条件が1つ外れる／不明、土地値不明、1棟は B。複数条件外は C。117 代行は B。期間外・上限超過の A 候補も B にする。
- **試運転と有効化**：既定は A を「送るはずだった」と匿名のログに記録。導入時は共有キュー用の `20261205_inquiry_gate_enqueue.sql` をコード切替前に適用する。Mac worker と Vercel 予備側の更新を確認後、本人了承を得たこんぶ隊長が `config/kurashift_re_inquiry_auto.yaml` の `property_gate_trial.live_send` を `true` にして Mac へ反映する。実送信は当日予約を Mac の 511 が再判定し既存テンプレで実行。次の走査で送信結果から #report に1行通知する。試行を止める時は同じ値を `false` に戻す。
- **全停止（止める1行）**: `config/kurashift_re_inquiry_auto.yaml` の `inquiry_send_stop: true`（または env／リポ変数 `JARVIS_INQUIRY_SEND_STOP=1`）。効く所: 511 キュー積み・Tier3・送信本体（`send_inquiry`）・Mac job worker（問合せジョブを queued のまま残す）・GHA ping（Vercel 予備を呼ばない）。Vercel 本体は env だけ見る。設定が読めない時は止める側に倒す。
  - GHA は main の設定を読む。Mac は `~/git-repos` の checkout を読む（main 追従が遅れると効かないので、急ぎは env／リポ変数）。

## きっかけ（確定 2026-10-12）

| 種別 | 正 |
|---|---|
| **本線・イベント** | Grok `[Grok調査]` 取込後（朝バンドル／昼 11:00 noon） |
| **本線・時間** | **毎日 11:15 JST** — launchd（取りこぼし） |
| 副・手動 | `--scan --post` / `--deal-id … --post` / `degraded.py` |
| 使わない | Cursor 会話必須にすること／400室ミックス相乗り |

## ゴール・報告

| 項目 | 正 |
|---|---|
| **B 要判断** | Slack **`#consult`**（deal_id・見てほしい3点・Yes/No URL） |
| **A 自動** | Slack **`#report`** 1行。自動送信の条件がそろえば **511 の送信キュー**（上限・全停止・orca は 511 側で判定） |
| **C 報告のみ** | Slack **`#report`** 日次ダイジェスト（1日1通） |
| **出さない** | 対外メール送信・Web再調査 |
| **ログ** | 社員フォルダ `logs/` ／ Mac `~/Library/Logs/jarvis_property_gate/` |

## 型（5ステップ）

1. **起動** — 取込後／11:15／手動  
2. **修復** — `kurashift_handoff` 誤ラベル `awaiting_grok` → `awaiting_first_inquiry`（`--heal-handoff`）  
3. **取得** — deals の score・聞く価値・inquiry_action・inquiry_status・To（要約フィールドのみ）  
4. **振分** — **A** 自動／**B** 要人／**C** 報告のみ（`source=orca` は必ず **B**）  
5. **報告** — B→`#consult`、A/C→`#report`。**送信はしない**（Yes 後は **511**）

```mermaid
flowchart TD
  ingest[Grok取込or11:15] --> heal[heal-handoff]
  tier3["GHA Tier3 候補（1日4回）"] --> classify
  heal --> classify[A/B/C振分 source=orcaは必ずB]
  classify -->|A| reportA["#report 1行"]
  classify -->|A 自動条件| agent511
  classify -->|B| consult["#consult Yes/Noカード"]
  classify -->|C| digest["#report ダイジェスト"]
  consult --> yesno[松野 Yes/No]
  yesno -->|Yes| agent511["511 送信キュー（上限・全停止）"]
  agent511 --> worker["Mac job worker（予備: Vercel）"]
```

## 最小実装

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
# 上限時・定常と同じ一発
~/selenium_env/venv/bin/python scripts/jarvis_property_gate_degraded.py
# 部品
~/selenium_env/venv/bin/python scripts/jarvis_property_gate_114.py --heal-handoff
~/selenium_env/venv/bin/python scripts/jarvis_property_gate_114.py --scan --post
```

設置: `~/git-repos/launchd/install_property_gate_114_launchd.sh`  
無効: `JARVIS_PROPERTY_GATE_DISABLE=1`（114／511 の振分ごと止める）  
問合せ送信だけ全部止める: `config/kurashift_re_inquiry_auto.yaml` の `inquiry_send_stop: true`（または `JARVIS_INQUIRY_SEND_STOP=1`）

## 改善ログ（フロー側）

| 日付 | 変更 |
|---|---|
| 2026-10-09 | 型だけ記載 |
| 2026-10-12 | A/B/C・Slack・CLI 具体化 |
| 2026-10-12 | **本線を launchd／朝バンドル／degraded に確定**（Jarvis上限でも可） |
| 2026-10-12 | FlowForge キャンバスを heal→A/B/C→Slack に同期（設計図） |
| 2026-12-05 | 送信経路を 114→511 の1本に。Tier3 定時の直接送信をやめ 114 振分へ。1日上限は 511 側で全経路まとめて数える。source=orca は必ず B。全停止 `inquiry_send_stop` を追加 |
