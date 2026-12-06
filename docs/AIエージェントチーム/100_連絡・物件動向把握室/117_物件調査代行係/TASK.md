# TASK — 117 物件調査代行係

規格: [`30_共通Agentフォルダ規格_BCP`](../../30_共通Agentフォルダ規格_BCP_20261017.md)

| 項目 | 値 |
|---|---|
| task_id | `20261206-117-stage1-trial`（Orca task_74103a817748） |
| agent_id | 117 |
| executor | claude_code（大佐の工兵・Miss Lemon） |
| status | done |
| started_at | 2026-12-06 |
| finished_at | 2026-12-06 |

## 依頼

大佐（2026-12-06・松野さんの方針「設計 v3 は固まったので渋らず実装へ進め、動かしながら磨く」）: 第1段＝試運転できる形まで。途中で担当の割り振り変更（松野さん 12/6）と review_log の形（PR #869）を反映。

## 完了条件

- [x] 工程00〜04・06〜09・11・12 を試運転用プログラムで動く形に（書き込みは `~/.jarvis_state/117/` だけ）
- [x] 工程05 は手で1回（公開情報だけ・最大2件）。工程10 は器だけ
- [x] 重ねて起動しても二重に処理しない／失敗時に報告文が残る（テスト）
- [x] flow.json の implementation・run_state・evidence を実物に合わせる。review_log に1行ずつ
- [x] テスト `scripts/tests/test_property_research_117.py`

## 今回やっていないこと（松野さんの了承が要る）

KURASHIFT deals への書込・Slack 投稿・定時の登録・114/511 の変更・問合せ・ログイン・資料請求。

## 前回

`20261205-117-setup`（フォルダ構成・FlowForge 初期登録・done）。
