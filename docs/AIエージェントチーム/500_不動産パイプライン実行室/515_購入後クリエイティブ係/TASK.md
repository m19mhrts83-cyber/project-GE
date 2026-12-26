# TASK — 515 購入後クリエイティブ係

規格: [`30_共通Agentフォルダ規格_BCP`](../../30_共通Agentフォルダ規格_BCP_20261017.md)

| 項目 | 値 |
|---|---|
| task_id | アイテム520（余り枠シリーズ③・試運転 → 運用） |
| agent_id | 515 |
| executor | claude_code |
| status | 運用（Q1〜Q7 確定・2026-12-26） |
| started_at | 2026-12-26 |
| finished_at | 2026-12-26 |

## 依頼

515 を運用にする。手順は [CLAUDE.md](./CLAUDE.md) §6b・§6c。入力は募集の facts（OneDrive）。書くのは `--apply`、送るのは `--post` の時だけ。

## 完了条件

- [x] 期待する成果物が `output/`（または記した外部パス）にある
- [x] `tests/` のチェックを通す
- [ ] 必要なとき Slack `#report`／`#consult`／`#ops` に報告

## 成果物

- `scripts/jarvis_post_purchase_creative_trial_515.py`・`scripts/tests/test_post_purchase_creative_trial_515.py`
- `flow.json`（n01〜n09）・`未決の一覧_20261226.md`
- `~/.jarvis_state/515/`（ログと撮影の指示・リポの外）

## メモ・障害

- 2026-12-26 試運転3回（ok・送信0・反映0）の後、松野さんの了承で運用へ。定時は作らない
- 未確認: 実物の facts への書き出し（`--apply`）と実送信（`--post`）はまだ1回も無い。最初の回で確かめる
