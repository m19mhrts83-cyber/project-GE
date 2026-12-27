# TASK — 812 残り棚棚卸し係

規格: [`30_共通Agentフォルダ規格_BCP`](../../30_共通Agentフォルダ規格_BCP_20261017.md)

| 項目 | 値 |
|---|---|
| task_id | アイテム520（余り枠シリーズ③・試運転） |
| agent_id | 812 |
| executor | claude_code（試運転）。定時は未登録 |
| status | 試運転（未決 Q1〜Q5 は松野さんの決定待ち） |
| started_at | 2026-12-27 |
| finished_at | |

## 依頼

まだ動いていない 812 を、試運転で動く版まで作る。送信・削除・お金・本番の書き込みはしない。型は 314（業務品質監査係）と 715（家族会議週次係）。

## 完了条件

- [x] `flow.json` の工程8を埋め、未決（赤）・仮置き（黄）と問い Q1〜Q5 を並べた
- [x] `python3 -m unittest scripts/tests/test_shelf_inventory_812.py` が通る
- [x] 試運転を1回実行し `~/.jarvis_state/812/trial.log` に残した（run 812-20261227T172508・ok）
- [ ] 未決の問い Q1〜Q5 を松野さんが決める
- [ ] registry の段階を「候補」から上げる

## 成果物

- `scripts/jarvis_shelf_inventory_812.py`・`scripts/tests/test_shelf_inventory_812.py`・`.github/workflows/shelf-trial-812-test.yml`
- `flow.json`（n01〜n08）／`flow.md`

## メモ・障害

- 残り棚の md は 2026-08-30 が最後の更新。今も使う棚かは未確認（flow.json U2）。
