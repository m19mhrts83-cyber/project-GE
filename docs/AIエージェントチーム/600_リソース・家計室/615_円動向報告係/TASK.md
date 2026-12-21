# TASK — 615 円動向報告係

規格: [`30_共通Agentフォルダ規格_BCP`](../../30_共通Agentフォルダ規格_BCP_20261017.md)

| 項目 | 値 |
|---|---|
| task_id | アイテム520（余り枠シリーズ③・試運転） |
| agent_id | 615 |
| executor | claude_code（試運転）／gha（本線 yen-rate-watch.yml・月木 08:00） |
| status | 試運転（2026-12-21・dry-run のみ） |
| started_at | 2026-12-21 |
| finished_at | |

## 依頼

試運転を回す: `python3 scripts/jarvis_yen_trial_615.py trial`（読むだけ・dry-run）。手順・範囲は [CLAUDE.md](./CLAUDE.md) §6b。入力は公開の相場（Yahoo→Frankfurter・無料・キー不要）。`--sample` で架空の値でも動く。本線は GHA（月・木）で稼働中で、この TASK では触らない。

## 完了条件

- [ ] 期待する成果物が `output/`（または記した外部パス）にある
- [ ] `python3 -m unittest scripts/tests/test_yen_trial_615.py` が通る
- [ ] `~/.jarvis_state/615/` に run の記録がある
- [ ] 未決の問い（`flow.json` の `decisions` Q1〜Q8）を松野さんが決める（決まるまで定時・本線の変更はしない）
- [ ] 必要なとき Slack `#report`／`#consult`／`#ops` に報告

## 成果物

- `scripts/jarvis_yen_trial_615.py`・`scripts/tests/test_yen_trial_615.py`
- `flow.json`（n01〜n13・未決は `mark`）
- `~/.jarvis_state/615/`（ログ・リポの外）

## メモ・障害

- 2026-12-21 試運転は読むだけ。送信0・削除0・本番の表への書き込み0。定時は登録していない。registry の状態（設計中）は変えていない（Q8）
- 
