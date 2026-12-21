# パートナーDXコーチング — Grok 反映（索引）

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
**所属**: **ホークアイ（参謀）**傘下（`@ホーク`）

## 部署の位置づけ

| 項目 | 正 |
|---|---|
| **部署名** | パートナーDXコーチング |
| **対象** | **本業の社外DXパートナー**（**AI推進 · BI推進 · DX業務委託** · Shift AI · ワールドインテック） |
| **別部署** | 215大家（LEAF等）· 家族 · 不動産 · 総務 |
| **助言の宛先** | 常にマサハル |

## Grok Bot 一覧

| Bot | paste | Drive B1 |
|---|---|---|
| **パートナーDX統括** | `config/grok_partner_dx_manager_grok_paste.md` | `B1_統括_Instructions_全文.txt` |
| **シフトAIアドバイザー** | `config/grok_shift_ai_advisor_grok_paste.md` | `B1_シフトAI_Instructions_全文.txt` |
| **ワールドインテックアドバイザー** | `config/grok_world_intec_advisor_grok_paste.md` | `B1_ワールドインテック_Instructions_全文.txt` |

## 川畑との切り分け

| Bot | 対象 |
|---|---|
| **川畑コーチ** | 社内 · 川畑本人 |
| **シフトAIアドバイザー** | 社外 · Shift AI |

## チャンネル

- **パートナーDXコーチングチーム**（統括＋2アドバイザー）— ✅ UI 反映済（2026-08-28）
- 松野入口: `@パートナーDX統括`

## 週次

`config/grok_partner_dx_routine_週次.md`

## JarvisBox

`【with Grok bot】/30_shared_working/2026-08-28_パートナーDXコーチング_Bot新設/`

## 組織索引

`config/grok_org_handoff_index.md`
