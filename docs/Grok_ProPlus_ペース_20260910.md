# Grok Bot — Pro Plus ペース（週次枠が週中で枯れない運用）

> 2026-12-09: 本文の `kurashift_{re,mgmt}_vendor_list.yaml` は廃止。台帳と設定の正本は Supabase の業者表・`kurashift_vendor_list_settings`。

**日付**: 2026-09-10  
**前提**: Cursor **Pro Plus** のまま（Ultra へは当面上げない）。Grok Bot の週次リセットまで枠が持つペースにする。

## 結論（1行）

**開拓は落とす。朝の必須だけ残す。個別依頼は「今日の枠に乗る？」を先に見る。**

## いまの優先順位（確認済み）

| 順 | 残す | 理由 |
|---|---|---|
| 1 | **仲介返信 18:00** | 買い進めの本線。削らない |
| 2 | **本日分 9:00**（薄い版） | S2 送信＋S1キュー1件。探索・S9は抑える |
| 3 | **天気 6:30** | 定型・軽い。ch直投のみ |
| 4 | **週次（日）** | ホーク統括・家族コーチ等。平日枠を食わない |
| 5 | **S1物件探し 10:30** | **月・水・金のみ**・問合せ上限1 |
| — | S4 / S9 / 探索大量 / Jarvisボックス連打 | **落とす・間引く** |

## 数値（正本）

| 項目 | 旧（枯れていたペース） | **Pro+ 持続** |
|---|---|---|
| S2 送信 `daily_outreach_limit` | 5（Phase2） | **3** |
| S2 探索 `daily_discovery_limit` | 5 | **1** |
| S1 キュー消化 | 1 | **1**（維持） |
| S1物件探し | 毎日・Phase可変 | **月水金のみ・上限1** |
| S9 管理会社 | 最大2・任意 | **既定スキップ／やる日は1** |
| S4 修繕 | 毎日1〜2 | **生存キュー優先のみ。新規探索は週2まで** |
| Jarvisボックス（hawk / re） | 2〜3時間おき | **各1回/日**（例: 14:00） |

YAML 正本:

- `config/kurashift_re_vendor_list.yaml`（`pace_profile: pro_plus_sustain`）
- `config/kurashift_mgmt_vendor_list.yaml`

ルーティン正本:

- `config/grok_bucho_routine_本日分.md`
- `config/grok_bucho_routine_S1物件探し.md`
- `config/grok_bucho_routine_Jarvisボックス.md`
- `config/grok_hawk_routine_Jarvisボックス.md`

## 個別依頼のルール（松野・Jarvis）

枠が薄い週は:

1. **「今日の必須に乗せる／翌日以降」**を先に決める
2. 重いもの（ポータル横断・長文調査・複数社送信）は **本日分の枠に含めるか、明示日をずらす**
3. Ultra 検討は **Pro+ でも週次リセット前に枯れるのが常態化してから**

## Grok UI でやること（1回）

1. ルーティン「本日分」「S1物件探し」「Jarvisボックス」2本の指示を git 正本で差し替え
2. S1物件探しのスケジュールを **月・水・金 10:30** に変更（火木土は OFF）
3. Jarvisボックス（参謀室・不動産Daily）を **各1スロット/日** に減らす

## 戻し方（枠に余裕が出たら）

| 段階 | 変更 |
|---|---|
| A | discovery 1→2、S1探しを平日毎日 |
| B | S2 送信 3→5（Phase2 上限） |
| C | Jarvisボックスを 2回/日 |

Ultra は必須ではない。戻しは A→B の順。
