# TASK — 515 購入後クリエイティブ係

規格: [`30_共通Agentフォルダ規格_BCP`](../../30_共通Agentフォルダ規格_BCP_20261017.md)

| 項目 | 値 |
|---|---|
| task_id | アイテム520（余り枠シリーズ③・試運転） |
| agent_id | 515 |
| executor | claude_code |
| status | 試運転まで完了・未決 Q1〜Q7 の回答待ち |
| started_at | 2026-12-26 |
| finished_at | |

## 依頼

515 を試運転で動く形にする。手順は [CLAUDE.md](./CLAUDE.md) §6b。入力は募集の facts（OneDrive・読むだけ）。

## 完了条件

- [ ] 期待する成果物が `output/`（または記した外部パス）にある
- [ ] `tests/` のチェックを通す
- [ ] 必要なとき Slack `#report`／`#consult`／`#ops` に報告

## 成果物

- `scripts/jarvis_post_purchase_creative_trial_515.py`・`scripts/tests/test_post_purchase_creative_trial_515.py`
- `flow.json`（n01〜n09）・`未決の一覧_20261226.md`
- `~/.jarvis_state/515/`（ログと撮影の指示・リポの外）

## メモ・障害

- 2026-12-26 試運転は読むだけ。送信0・削除0・書き込み0。定時は登録していない。registry の状態（候補）は変えていない
