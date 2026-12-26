# TASK — 513 需給・ペルソナ材料係

規格: [`30_共通Agentフォルダ規格_BCP`](../../30_共通Agentフォルダ規格_BCP_20261017.md)

| 項目 | 値 |
|---|---|
| task_id | アイテム520（余り枠シリーズ③・試運転） |
| agent_id | 513 |
| executor | claude_code |
| status | 運用（2026-12-26 松野さん決定・Q1〜Q9 全部 A）。定時の登録はマージ後に大佐 |
| started_at | 2026-12-26 |
| finished_at | 2026-12-26 |

## 依頼

513 を運用で動かす。手順は [CLAUDE.md](./CLAUDE.md) §6b。入力は需給ノート（ローカル）と案件の台帳（読むだけ）。

## 完了条件

- [ ] 期待する成果物が `output/`（または記した外部パス）にある
- [ ] `tests/` のチェックを通す
- [ ] 必要なとき Slack `#report`／`#consult`／`#ops` に報告

## 成果物

- `scripts/jarvis_demand_persona_trial_513.py`・`scripts/tests/test_demand_persona_trial_513.py`
- `launchd/demand_persona_513_runner.sh`・`scripts/install_demand_persona_513_launchd.sh`
- `flow.json`（n01〜n08）・`未決の一覧_20261226.md`
- `~/.jarvis_state/513/`（ログ・リポの外）

## メモ・障害

- 2026-12-26 試運転3回（ok・失敗0・書込0）のあと運用へ。定時の登録（マージ後）: `zsh ~/git-repos/scripts/install_demand_persona_513_launchd.sh`
