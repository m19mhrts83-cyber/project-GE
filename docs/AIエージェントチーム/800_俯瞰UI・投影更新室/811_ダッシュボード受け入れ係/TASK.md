# TASK — 811 ダッシュボード受け入れ係

規格: [`30_共通Agentフォルダ規格_BCP`](../../30_共通Agentフォルダ規格_BCP_20261017.md)

| 項目 | 値 |
|---|---|
| task_id | アイテム520（余り枠シリーズ③・試運転） |
| agent_id | 811 |
| executor | claude_code（試運転）。定時は未登録 |
| status | 試運転（未決 Q1〜Q6 は松野さんの決定待ち） |
| started_at | 2026-12-27 |
| finished_at | |

## 依頼

まだ動いていない 811 を、試運転で動く版まで作る。送信・削除・お金・本番 DB の変更・ログインはしない。型は同じ室の 814（Jarvisダッシュボード更新係）。

## 完了条件

- [x] `flow.json` の工程8を埋め、未決（赤）・仮置き（黄）と問い Q1〜Q6 を並べた
- [x] `python3 -m unittest scripts/tests/test_dashboard_acceptance_811.py` が通る
- [x] 試運転を1回実行し `~/git-repos/.jarvis_state/811/trial.log` に残した（run 811-20261227T012606・ok）
- [x] 配備の失敗（回数の上限）を「待ち」と取り違えるバグを直した（2026-12-29・run 811-20261229T012549 で failed と判定）
- [ ] 未決の問い Q1〜Q6 を松野さんが決める
- [ ] registry の段階を「候補」から上げる

## 成果物

- `scripts/jarvis_dashboard_acceptance_811.py`・`scripts/tests/test_dashboard_acceptance_811.py`・`.github/workflows/dashboard-trial-811-test.yml`
- `flow.json`（n01〜n08）／`flow.md`

## メモ・障害

- 試運転は画面を開かない。描かれた数字・見た目は未確認（flow.json U1）。
