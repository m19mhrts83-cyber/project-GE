# TASK — 613 Zaim鮮度・二重取込係

規格: [`30_共通Agentフォルダ規格_BCP`](../../30_共通Agentフォルダ規格_BCP_20261017.md)

| 項目 | 値 |
|---|---|
| task_id | アイテム520（余り枠シリーズ③・試運転） |
| agent_id | 613 |
| executor | claude_code（試運転 dry-run） |
| status | trial（試運転済み・本番未接続） |
| started_at | 2026-12-21 |
| finished_at | |

## 依頼

試運転を回す: `python3 scripts/jarvis_zaim_freshness_613.py trial`（読むだけ・dry-run）。手順・範囲は [CLAUDE.md](./CLAUDE.md) §6b。入力は ~/git-repos/.jarvis_state の既存の書き出し（なければ `--sample`）。

## 完了条件

- [ ] 期待する成果物が `output/`（または記した外部パス）にある
- [ ] `python3 -m unittest scripts/tests/test_zaim_freshness_613.py` が通る
- [ ] `~/.jarvis_state/613/` に run の記録がある（口座名・店名・金額なし）
- [ ] 必要なとき Slack `#report`／`#consult`／`#ops` に報告

## 成果物

- `scripts/jarvis_zaim_freshness_613.py`・`scripts/tests/test_zaim_freshness_613.py`
- `~/.jarvis_state/613/`（ログ・リポの外）

## メモ・障害

- 本番へ上げるのは松野さんの了承後（定時の登録・Slack 投稿・runner への組み込みはしていない）
