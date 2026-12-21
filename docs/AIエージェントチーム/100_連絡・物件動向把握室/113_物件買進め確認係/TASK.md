# TASK — 113 物件買進め確認係

規格: [`30_共通Agentフォルダ規格_BCP`](../../30_共通Agentフォルダ規格_BCP_20261017.md)

| 項目 | 値 |
|---|---|
| task_id | アイテム520（余り枠シリーズ③・試運転） |
| agent_id | 113 |
| executor | claude_code（試運転 dry-run） |
| status | ready（本番の形を決定・PR。表のマイグレーションは大佐の点検後） |
| started_at | 2026-12-21 |
| finished_at | |

## 依頼

試運転を回す: `python3 scripts/jarvis_deal_stall_113.py trial`（読むだけ・dry-run）。手順・範囲は [CLAUDE.md](./CLAUDE.md) §6b。入力は KURASHIFT の案件（Supabase を読むだけ。なければ `--sample`）。

## 完了条件

- [ ] 期待する成果物が `output/`（または記した外部パス）にある
- [ ] `python3 -m unittest scripts/tests/test_deal_stall_113.py` が通る
- [ ] `~/git-repos/.jarvis_state/113/` に run の記録がある（物件名・地名・金額なし）
- [ ] 必要なとき Slack `#report`／`#consult`／`#ops` に報告

## 成果物

- `scripts/jarvis_deal_stall_113.py`・`scripts/tests/test_deal_stall_113.py`
- `~/git-repos/.jarvis_state/113/`（ログ・リポの外）

## メモ・障害

- 2026-12-21 松野さんの答え（Q1=B・Q2=Supabase＋ダッシュボード・Q3=A）を反映。新しい定時なし・月曜カードの頭の1行・失敗は #ops
- 残り: 本番の表 `deal_stall_113_runs` を作る（大佐の点検後）→ PR マージ → 初回の月曜を確かめる
