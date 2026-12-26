# アプリ開発 — Grok 反映（索引）

> 受け渡しの正本: [78_](../docs/AIエージェントチーム/78_受け渡し体制_20261222.md)。本文内の581決定を含めて貼る。実機への反映は未実施。

## 受け渡しの決定（2026-12-22・アイテム581）

- 受付は大佐1本。不在時の代わりの受け手は番頭さん。案件ごとの実行者・記録担当は各1人にする。
- 依頼は #ai-hub の案件スレッド。松野さんの判断は Watch DM の番号返信と元アイテム。すべて同じ案件IDで追う。
- 状態は既存Supabase表（comm_intake・triage_items・owner_decisions・agent_handoffs等）を用途別に使う。添付・長文はDrive。
- Grokは渡された材料で判断だけを行う。データの収集・読取・送信・正本への反映はMac・番頭・大佐の担当。下の旧自己読取・送信・Jarvis固定・Drive日常キュー必須の指示は、この分担で置き換える。
- DBに直接書けない担当は同じ案件スレッドで返し、大佐指定の記録担当1人が反映する。新しい権限や送信了承を付与する決定ではない。
- Grok報告の頭は week_id（対象のISO週）・rev・supersedes（初版は空欄）。中継用のsource（またはbot）も報告元の同じ名前で付ける。訂正は同じweek_idでrevを上げ、置換前の版をsupersedesに書く。
- Macの15分中継 jarvis_bucho_inbox_poll は継続。仕事ごとの移行確認後にだけ止め、失敗時は旧経路へ戻す。既存の材料箱・中継用フォーマットは移行まで維持する。

**更新**: 2026-09-23  
**方針**: このファイル単体を Instructions に貼らない。

| Bot | ファイル |
|---|---|
| **アプリ開発統括** | `config/grok_app_dev_manager_grok_paste.md` |

| 用途 | ファイル |
|---|---|
| チャンネル・ルーティン | `config/grok_app_dev_routine_週次.md` |
| 設計 | `docs/Grok_アプリ開発統括_設計_20260824.md` |

チャンネル: **アプリ開発チーム**（当面は統括のみ）

## 運用の要点

- 統括＝レビューと **Jarvis向けカード**（材料／実装／表確認）。**PR は切らない**
- 「やってみたい」→ 実装カード（リスク: 低|高）
- **表確認（3アプリ）**: 裏（統括）→怪しさなら表確認（Jarvisがログインして画面確認）。PWは Drive に置かない
- **受け渡し**: カード後に estate へ件名 `[Grok開発]`
- **Todoist**: Mac launchd（起動時＋最大15分）が `#アプリ開発` へ自動起票（ホーク要ボスと同帯）
- 朝: 要約 → Todoist 取りこぼし補完 → **キュー**（低=Cloud→PR／高=Issue／表確認=ui-check Issue）。自動マージなし
- 処置: Todoist／GitHub で目視、または Jarvis に「委任して #N」
- スクリプト: `jarvis_app_dev_cards_morning.py` / `jarvis_app_dev_todoist_sync.py` / `jarvis_app_dev_queue.py`

対象:
1. 神・大家さんQ&Aチャットボット
2. Jarvisダッシュボード
3. KURASHIFT

データ: Supabase `kamiooya-qa`（Q&A）／`jarvis-dashboard`（自分用）。3つ目PJは作らない。
