# 総務計画コーチング — Grok 反映（索引）

> 受け渡しの正本: [78_](../docs/AIエージェントチーム/78_受け渡し体制_20261222.md)。本文内の581決定を含めて貼る。実機への反映は未実施。

## 受け渡しの決定（2026-12-22・アイテム581）

- 受付は大佐1本。不在時の代わりの受け手は番頭さん。案件ごとの実行者・記録担当は各1人にする。
- 依頼は #ai-hub の案件スレッド。松野さんの判断は Watch DM の番号返信と元アイテム。すべて同じ案件IDで追う。
- 状態は既存Supabase表（comm_intake・triage_items・owner_decisions・agent_handoffs等）を用途別に使う。添付・長文はDrive。
- Grokは渡された材料で判断だけを行う。データの収集・読取・送信・正本への反映はMac・番頭・大佐の担当。下の旧自己読取・送信・Jarvis固定・Drive日常キュー必須の指示は、この分担で置き換える。
- DBに直接書けない担当は同じ案件スレッドで返し、大佐指定の記録担当1人が反映する。新しい権限や送信了承を付与する決定ではない。
- Grok報告の頭は week_id（対象のISO週）・rev・supersedes（初版は空欄）。中継用のsource（またはbot）も報告元の同じ名前で付ける。訂正は同じweek_idでrevを上げ、置換前の版をsupersedesに書く。
- Macの15分中継 jarvis_bucho_inbox_poll は継続。仕事ごとの移行確認後にだけ止め、失敗時は旧経路へ戻す。既存の材料箱・中継用フォーマットは移行まで維持する。

**更新**: 2026-08-28  
**方針**: このファイル単体を Instructions に貼らない。各 Bot の paste 正本を説明欄へ。

## 部署の位置づけ

| 項目 | 正 |
|---|---|
| **部署名** | 総務計画コーチング |
| **統括** | **総務計画T統括**＝マサハルの **分身** |
| **別部署** | 家族コーチング／不動産／アプリ開発と混同しない |
| **助言の宛先** | 常にマサハル（メンバー本人への説教 Bot ではない） |

## AI三柱（松野直属 · 本部署との関係）

| 柱 | 愛称 | 本体 | 本部署との関係 |
|---|---|---|---|
| 右腕 | **Jarvis** | Cursor / Mac | `--target somu` · `outbox_to_teams/somu/` 先読み |
| 左腕 | **ホークアイ（参謀）** | Grok | 横断入口 · `@総務計画T統括` へ委譲 |
| 第三柱 | **カール** | Gemini | ★Journal 振り返り · **管轄外** |

**1行**: 実行→Jarvis｜戦略・Bot→ホークアイ｜振り返り→カール

## Grok「説明」欄に貼るファイル（正本）

| Bot（Grok UI 名） | ファイル | 対象 |
|---|---|---|
| **総務計画T統括** | `config/grok_somu_keikaku_manager_grok_paste.md` | 分身・振り分け・**宇製造リソース実務**・標準学習 |
| **磯崎コーチ** | `config/grok_isozaki_coach_grok_paste.md` | 磯崎 |
| **田中コーチ** | `config/grok_tanaka_coach_grok_paste.md` | 田中（**安全担当**・安全DX連携） |
| **山下コーチ** | `config/grok_yamashita_coach_grok_paste.md` | 山下 |
| **川畑コーチ** | `config/grok_kawabata_coach_grok_paste.md` | 川畑（川端は誤記） |
| **慎二コーチ** | `config/grok_shinji_coach_grok_paste.md` | **太田慎二** |
| **中島アドバイザー** | `config/grok_nakajima_advisor_grok_paste.md` | **中島新**（企画・事業部リソース／遠隔地） |
| **太田アドバイザー** | `config/grok_ota_akitsugu_advisor_grok_paste.md` | **太田章嗣**（リソース司令塔・**標準精通**） |
| **今井部長アドバイザー** | `config/grok_imai_bucho_advisor_grok_paste.md` | 今井部長（報告・相談・部方針） |
| **大原次長アドバイザー** | `config/grok_ohara_jicho_advisor_grok_paste.md` | 大原次長（調整・資料磨き） |
| **蜂谷課長アドバイザー** | `config/grok_hachiya_kacho_advisor_grok_paste.md` | 蜂谷課長（八谷＝同一。課長層展開） |

## 太田の切り分け（必須）

| Bot | 対象 | 関係 |
|---|---|---|
| 太田アドバイザー | 太田**章嗣** | 企画・司令塔 |
| 慎二コーチ | 太田**慎二** | 総務計画T・DX直属 |

## チャンネル（方式C · **2ch**）

| ch | メンバー |
|---|---|
| **総務計画コーチング · コーチ** | 総務計画T統括 ＋ コーチ5（磯崎・田中・山下・川畑・慎二） |
| **総務計画コーチング · アドバイザー** | アドバイザー5（中島・太田章嗣・今井・大原・蜂谷） |

- 松野は原則 `@総務計画T統括`（コーチ ch）。アドバイザー単独はアドバイザー ch
- **ホークアイ（参謀）**（`@ホーク`）は横断入口。統括への委譲可

## 定型チャット

| 用途 | 文 |
|---|---|
| 週次まとめ | `@総務計画T統括 【今週】作戦タイムとJournalからメンバー別に振ってまとめ。` |
| 分身・委譲 | `@総務計画T統括 【分身】抱え込んでいる案件をパス先とチケット化まで提案して。` |
| 直メンション例 | `@慎二コーチ 【材料】…` / `@中島アドバイザー 【材料】…` / `@太田アドバイザー 【材料】…` |

## 週次ルーティン（2本）

| ch | 名前 | 時刻 | 正本 |
|---|---|---|---|
| **コーチ** | `総務計画コーチング · 週次` | 金曜 **18:00** | `config/grok_somu_keikaku_routine_週次.md` |
| **アドバイザー** | `総務計画 · アドバイザー週次` | 金曜 **18:15** | `config/grok_somu_keikaku_routine_週次_アドバイザー.md` |

Drive 手順: `30_shared_working/2026-08-28_総務計画コーチング_Bot新設/B0_週次ルーティン_追加.md`

## JarvisBox

| フォルダ | 用途 |
|---|---|
| `outbox_to_teams/somu/` | Jarvis `--target somu` · **統括が先読み** |
| `10_inbox_from_grok/` | 完了報告 → Jarvis |
| セットアップ正本 | `30_shared_working/2026-08-28_総務計画コーチング_Bot新設/` |

## 関連

- 家族コーチ索引: `config/grok_family_coaching_handoff_paste.md`（別部署）
